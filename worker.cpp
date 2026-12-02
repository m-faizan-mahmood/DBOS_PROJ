#include <iostream>
#include <fstream>
#include <sstream>
#include <vector>
#include <string>
#include <pthread.h>
#include <semaphore.h>
#include <unistd.h>
#include <cstdlib>
#include <chrono>
#include <algorithm>
#include <cerrno>

using namespace std;

const int N = 4;              // Processing threads
const int K = 2;              // Preparation stations
const int R = 500000;         // Race experiment repetitions


struct Order {
    int order_id;
    int portions;
};

struct ThreadData {
    int thread_id;
    int start;
    int end;

    vector<Order>* orders;

    int local_count;
    int local_portions;

    bool detached_mode;
};

struct RaceData {
    int thread_id;
    bool use_mutex;
};


int shared_orders = 0;
int shared_portions = 0;

int current_occupancy = 0;
int maximum_occupancy = 0;

// Race experiment counter
int race_counter = 0;


pthread_mutex_t counter_mutex;
pthread_mutex_t occupancy_mutex;
pthread_mutex_t race_mutex;

sem_t station_semaphore;
sem_t completion_semaphore;


void* processOrders(void* arg) {
    ThreadData* data = static_cast<ThreadData*>(arg);

    data->local_count = 0;
    data->local_portions = 0;

    cout << "Thread " << data->thread_id
         << " processing records "
         << data->start << " to "
         << data->end - 1 << endl;

    for (int i = data->start; i < data->end; i++) {
        Order order = (*data->orders)[i];

        // Wait for an available preparation station.
        while (sem_wait(&station_semaphore) == -1) {
            if (errno != EINTR) {
                perror("sem_wait failed");
                return nullptr;
            }
        }

        // Enter preparation station.
        pthread_mutex_lock(&occupancy_mutex);

        current_occupancy++;

        if (current_occupancy > maximum_occupancy) {
            maximum_occupancy = current_occupancy;
        }

        cout << "Thread " << data->thread_id
             << " entered station. Occupancy: "
             << current_occupancy << endl;

        pthread_mutex_unlock(&occupancy_mutex);

        // Simulate preparation.
        usleep(200000);

        // Update local thread results.
        data->local_count++;
        data->local_portions += order.portions;

        // Update shared counters safely.
        pthread_mutex_lock(&counter_mutex);

        shared_orders++;
        shared_portions += order.portions;

        pthread_mutex_unlock(&counter_mutex);

        // Leave preparation station.
        pthread_mutex_lock(&occupancy_mutex);

        current_occupancy--;

        cout << "Thread " << data->thread_id
             << " leaving station. Occupancy: "
             << current_occupancy << endl;

        pthread_mutex_unlock(&occupancy_mutex);

        // Release preparation station.
        sem_post(&station_semaphore);
    }

    cout << "Thread " << data->thread_id
         << " processed " << data->local_count
         << " orders and "
         << data->local_portions
         << " portions." << endl;

    // Detached threads signal that they have finished.
    if (data->detached_mode) {
        sem_post(&completion_semaphore);
    }

    return nullptr;
}


void* counterExperiment(void* arg) {
    RaceData* data = static_cast<RaceData*>(arg);

    for (int i = 0; i < R; i++) {
        if (data->use_mutex) {
            // Protected increment.
            pthread_mutex_lock(&race_mutex);

            race_counter++;

            pthread_mutex_unlock(&race_mutex);
        } else {
            // Intentionally unsafe increment for the race experiment.
            race_counter++;
        }
    }

    return nullptr;
}


bool waitForProcessingThreads(
    pthread_t threads[],
    int createdThreads,
    const string& mode
) {
    bool success = true;

    if (mode == "joinable") {
        cout << "\nWaiting using pthread_join()..." << endl;

        for (int i = 0; i < createdThreads; i++) {
            int result = pthread_join(threads[i], nullptr);

            if (result != 0) {
                cerr << "pthread_join failed for thread "
                     << i << ": " << result << endl;
                success = false;
            }
        }
    } else {
        cout << "\nWaiting using completion semaphore..." << endl;

        for (int i = 0; i < createdThreads; i++) {
            while (sem_wait(&completion_semaphore) == -1) {
                if (errno != EINTR) {
                    perror("completion sem_wait failed");
                    success = false;
                    break;
                }
            }
        }
    }

    return success;
}


void cleanupSynchronizationObjects() {
    pthread_mutex_destroy(&counter_mutex);
    pthread_mutex_destroy(&occupancy_mutex);
    pthread_mutex_destroy(&race_mutex);

    sem_destroy(&station_semaphore);
    sem_destroy(&completion_semaphore);
}


int main(int argc, char* argv[]) {
    auto startTime = chrono::steady_clock::now();

    cout << "Worker started." << endl;
    cout << "Worker PID: " << getpid() << endl;
    cout << "Worker PPID: " << getppid() << endl;

    // --------------------------------------------------
    // Check command-line arguments
    // --------------------------------------------------

    if (argc < 2 || argc > 3) {
        cerr << "Usage: ./worker batch.csv [joinable|detached]"
             << endl;
        return 1;
    }

    string batchFile = argv[1];
    string mode = "joinable";

    if (argc == 3) {
        mode = argv[2];
    }

    if (mode != "joinable" && mode != "detached") {
        cerr << "Invalid mode. Use joinable or detached."
             << endl;
        return 1;
    }

    cout << "Thread mode: " << mode << endl;


    ifstream file(batchFile);

    if (!file.is_open()) {
        cerr << "Cannot open batch file: "
             << batchFile << endl;
        return 2;
    }

    string line;

    // Read and validate the CSV header.
    if (!getline(file, line)) {
        cerr << "Invalid CSV header." << endl;
        return 3;
    }

    // Remove Windows carriage return if the file uses CRLF.
    if (!line.empty() && line.back() == '\r') {
        line.pop_back();
    }

    if (line != "order_id,portions") {
        cerr << "Invalid CSV header." << endl;
        return 3;
    }

    vector<Order> orders;

    while (getline(file, line)) {
        // Remove Windows carriage return from each data row.
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }

        if (line.empty()) {
            continue;
        }

        stringstream ss(line);
        string idText;
        string portionsText;
        string extra;

        if (!getline(ss, idText, ',') ||
            !getline(ss, portionsText, ',') ||
            getline(ss, extra, ',')) {
            cerr << "Invalid CSV record." << endl;
            return 3;
        }

        try {
            Order order;

            size_t idUsed = 0;
            size_t portionsUsed = 0;

            order.order_id = stoi(idText, &idUsed);
            order.portions = stoi(portionsText, &portionsUsed);

            if (idUsed != idText.size() ||
                portionsUsed != portionsText.size() ||
                order.order_id <= 0 ||
                order.portions <= 0) {
                cerr << "Invalid order ID or portions." << endl;
                return 3;
            }

            orders.push_back(order);
        } catch (...) {
            cerr << "Invalid numeric data in batch." << endl;
            return 3;
        }
    }

    file.close();

    if (orders.empty()) {
        cerr << "No orders to process." << endl;
        return 4;
    }


    if (pthread_mutex_init(&counter_mutex, nullptr) != 0 ||
        pthread_mutex_init(&occupancy_mutex, nullptr) != 0 ||
        pthread_mutex_init(&race_mutex, nullptr) != 0) {
        cerr << "Failed to initialize mutexes." << endl;
        return 1;
    }

    if (sem_init(&station_semaphore, 0, K) == -1) {
        perror("station semaphore initialization failed");
        cleanupSynchronizationObjects();
        return 1;
    }

    if (sem_init(&completion_semaphore, 0, 0) == -1) {
        perror("completion semaphore initialization failed");
        cleanupSynchronizationObjects();
        return 1;
    }


    pthread_attr_t attr;

    if (pthread_attr_init(&attr) != 0) {
        cerr << "Failed to initialize pthread attributes." << endl;
        cleanupSynchronizationObjects();
        return 1;
    }

    size_t defaultStackSize = 0;

    pthread_attr_getstacksize(&attr, &defaultStackSize);

    long minimumStackSize = sysconf(_SC_THREAD_STACK_MIN);

    size_t customStackSize = max(
        static_cast<size_t>(1024) * 1024,
        static_cast<size_t>(minimumStackSize)
    );

    if (pthread_attr_setstacksize(&attr, customStackSize) != 0) {
        cerr << "Failed to set custom stack size." << endl;
        pthread_attr_destroy(&attr);
        cleanupSynchronizationObjects();
        return 1;
    }

    // Set detach state.
    if (mode == "joinable") {
        pthread_attr_setdetachstate(
            &attr,
            PTHREAD_CREATE_JOINABLE
        );
    } else {
        pthread_attr_setdetachstate(
            &attr,
            PTHREAD_CREATE_DETACHED
        );
    }

    int detachState = 0;
    pthread_attr_getdetachstate(&attr, &detachState);

    cout << "\n========== THREAD ATTRIBUTES ==========" << endl;

    cout << "Default stack size: "
         << defaultStackSize << " bytes" << endl;

    cout << "Custom stack size: "
         << customStackSize << " bytes" << endl;

    cout << "Detach state: "
         << (detachState == PTHREAD_CREATE_JOINABLE
             ? "JOINABLE"
             : "DETACHED")
         << endl;

    // --------------------------------------------------
    // Divide orders among N threads
    // --------------------------------------------------

    int totalOrders = static_cast<int>(orders.size());

    int base = totalOrders / N;
    int remainder = totalOrders % N;

    pthread_t threads[N];
    ThreadData threadData[N];

    int start = 0;
    int createdThreads = 0;
    bool threadCreationFailed = false;

    for (int i = 0; i < N; i++) {
        int count = base + (i < remainder ? 1 : 0);

        threadData[i].thread_id = i;
        threadData[i].start = start;
        threadData[i].end = start + count;
        threadData[i].orders = &orders;
        threadData[i].local_count = 0;
        threadData[i].local_portions = 0;
        threadData[i].detached_mode = (mode == "detached");

        start += count;

        int result = pthread_create(
            &threads[i],
            &attr,
            processOrders,
            &threadData[i]
        );

        if (result != 0) {
            cerr << "Failed to create thread "
                 << i << ": " << result << endl;

            threadCreationFailed = true;
            break;
        }

        createdThreads++;
    }

    // --------------------------------------------------
    // Wait for processing threads
    // --------------------------------------------------

    bool waitSucceeded = waitForProcessingThreads(
        threads,
        createdThreads,
        mode
    );

    // --------------------------------------------------
    // Handle processing-thread creation failure
    // --------------------------------------------------

    if (threadCreationFailed || !waitSucceeded) {
        cerr << "Worker stopped: not all processing threads "
             << "could be created or completed successfully."
             << endl;

        pthread_attr_destroy(&attr);
        cleanupSynchronizationObjects();

        return 1;
    }

    // --------------------------------------------------
    // Collect local results
    // --------------------------------------------------

    int totalLocalOrders = 0;
    int totalLocalPortions = 0;

    for (int i = 0; i < createdThreads; i++) {
        totalLocalOrders += threadData[i].local_count;
        totalLocalPortions += threadData[i].local_portions;
    }

    // --------------------------------------------------
    // Race condition experiment
    // --------------------------------------------------

    cout << "\n========== RACE CONDITION EXPERIMENT =========="
         << endl;

    pthread_t raceThreads[N];
    RaceData raceData[N];

    int expected = R * N;

    // --------------------------------------
    // Experiment 1: Without mutex
    // --------------------------------------

    race_counter = 0;

    cout << "\nExperiment 1: Synchronization DISABLED" << endl;

    int raceCreated = 0;
    bool raceCreationFailed = false;

    for (int i = 0; i < N; i++) {
        raceData[i].thread_id = i;
        raceData[i].use_mutex = false;

        int result = pthread_create(
            &raceThreads[i],
            nullptr,
            counterExperiment,
            &raceData[i]
        );

        if (result != 0) {
            cerr << "Failed to create race thread "
                 << i << ": " << result << endl;
            raceCreationFailed = true;
            break;
        }

        raceCreated++;
    }

    for (int i = 0; i < raceCreated; i++) {
        pthread_join(raceThreads[i], nullptr);
    }

    if (raceCreationFailed) {
        cerr << "Race experiment could not create all threads."
             << endl;
        pthread_attr_destroy(&attr);
        cleanupSynchronizationObjects();
        return 1;
    }

    cout << "Expected counter: " << expected << endl;
    cout << "Actual counter without mutex: "
         << race_counter << endl;

    // --------------------------------------
    // Experiment 2: With mutex
    // --------------------------------------

    race_counter = 0;

    cout << "\nExperiment 2: Synchronization ENABLED" << endl;

    raceCreated = 0;
    raceCreationFailed = false;

    for (int i = 0; i < N; i++) {
        raceData[i].thread_id = i;
        raceData[i].use_mutex = true;

        int result = pthread_create(
            &raceThreads[i],
            nullptr,
            counterExperiment,
            &raceData[i]
        );

        if (result != 0) {
            cerr << "Failed to create race thread "
                 << i << ": " << result << endl;
            raceCreationFailed = true;
            break;
        }

        raceCreated++;
    }

    for (int i = 0; i < raceCreated; i++) {
        pthread_join(raceThreads[i], nullptr);
    }

    if (raceCreationFailed) {
        cerr << "Race experiment could not create all threads."
             << endl;
        pthread_attr_destroy(&attr);
        cleanupSynchronizationObjects();
        return 1;
    }

    cout << "Expected counter: " << expected << endl;
    cout << "Actual counter with mutex: "
         << race_counter << endl;

    // --------------------------------------------------
    // Final summary
    // --------------------------------------------------

    auto endTime = chrono::steady_clock::now();

    double elapsedMilliseconds =
        chrono::duration<double, milli>(
            endTime - startTime
        ).count();

    cout << "\n========== SUMMARY ==========" << endl;

    cout << "Total orders in batch: "
         << totalOrders << endl;

    cout << "Threads created: "
         << createdThreads << endl;

    cout << "Sum of local order counts: "
         << totalLocalOrders << endl;

    cout << "Shared orders processed: "
         << shared_orders << endl;

    cout << "Sum of local portions: "
         << totalLocalPortions << endl;

    cout << "Shared portions prepared: "
         << shared_portions << endl;

    cout << "Maximum station occupancy: "
         << maximum_occupancy << endl;

    cout << "Preparation stations available: "
         << K << endl;

    cout << "Completion time: "
         << elapsedMilliseconds << " ms" << endl;

    // --------------------------------------------------
    // Cleanup
    // --------------------------------------------------

    pthread_attr_destroy(&attr);
    cleanupSynchronizationObjects();

    cout << "Worker finished." << endl;

    return 0;
}
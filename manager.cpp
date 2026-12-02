#include <iostream>
#include <fstream>
#include <string>
#include <cstdlib>
#include <cerrno>
#include <cstring>
#include <unistd.h>
#include <sys/wait.h>

using namespace std;

bool parsePositiveInt(const string& text, int& value) {
    if (text.empty()) {
        return false;
    }

    char* end = nullptr;
    errno = 0;
    long parsed = strtol(text.c_str(), &end, 10);

    if (errno != 0 || end == text.c_str() || *end != '\0' ||
        parsed <= 0 || parsed > 2147483647L) {
        return false;
    }

    value = static_cast<int>(parsed);
    return true;
}

string trim(const string& text) {
    const string whitespace = " \t\r\n";
    size_t first = text.find_first_not_of(whitespace);

    if (first == string::npos) {
        return "";
    }

    size_t last = text.find_last_not_of(whitespace);
    return text.substr(first, last - first + 1);
}

int validateBatch(const string& filename) {
    ifstream file(filename);

    if (!file.is_open()) {
        cerr << "Preflight failed: Cannot open batch file: "
             << filename << endl;
        return 2;
    }

    string header;

    if (!getline(file, header)) {
        cerr << "Preflight failed: CSV file is empty." << endl;
        return 3;
    }

    // Remove a trailing carriage return from Windows-style CSV files.
    if (!header.empty() && header.back() == '\r') {
        header.pop_back();
    }

    if (header != "order_id,portions") {
        cerr << "Preflight failed: Invalid CSV header. "
             << "Expected exactly: order_id,portions" << endl;
        return 3;
    }

    string line;
    int lineNumber = 1;
    int records = 0;

    while (getline(file, line)) {
        ++lineNumber;

        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }

        line = trim(line);

        if (line.empty()) {
            continue;
        }

        size_t comma = line.find(',');

        if (comma == string::npos ||
            line.find(',', comma + 1) != string::npos) {
            cerr << "Preflight failed: Invalid CSV row at line "
                 << lineNumber
                 << ". Expected order_id,portions." << endl;
            return 4;
        }

        string orderText = trim(line.substr(0, comma));
        string portionsText = trim(line.substr(comma + 1));

        int orderId = 0;
        int portions = 0;

        if (!parsePositiveInt(orderText, orderId) ||
            !parsePositiveInt(portionsText, portions)) {
            cerr << "Preflight failed: order_id and portions must "
                 << "be positive integers at line "
                 << lineNumber << "." << endl;
            return 4;
        }

        ++records;
    }

    if (records == 0) {
        cerr << "Preflight failed: CSV contains no order rows."
             << endl;
        return 5;
    }

    cout << "Preflight passed. Valid order rows: "
         << records << endl;

    return 0;
}

int waitForChild(pid_t childPid, const string& childName) {
    int status = 0;
    pid_t result;

    do {
        result = waitpid(childPid, &status, 0);
    } while (result == -1 && errno == EINTR);

    if (result == -1) {
        cerr << "Manager error: waitpid failed for "
             << childName << ": " << strerror(errno) << endl;
        return 1;
    }

    if (WIFEXITED(status)) {
        int exitCode = WEXITSTATUS(status);
        cout << childName << " exited normally with code: "
             << exitCode << endl;
        return exitCode;
    }

    if (WIFSIGNALED(status)) {
        cerr << childName << " was terminated by signal: "
             << WTERMSIG(status) << endl;
        return 128 + WTERMSIG(status);
    }

    cerr << childName << " ended unexpectedly." << endl;
    return 1;
}

int main(int argc, char* argv[]) {
    if (argc < 2 || argc > 3) {
        cerr << "Usage: " << argv[0]
             << " batch.csv [joinable|detached]" << endl;
        return 1;
    }

    string batchFile = argv[1];
    string threadMode = (argc == 3) ? argv[2] : "joinable";

    if (threadMode != "joinable" && threadMode != "detached") {
        cerr << "Manager error: Thread mode must be "
             << "joinable or detached." << endl;
        return 1;
    }

    cout << "========== MANAGER ==========" << endl;
    cout << "Manager PID: " << getpid() << endl;
    cout << "Manager PPID: " << getppid() << endl;
    cout << "Batch file: " << batchFile << endl;
    cout << "Thread mode: " << threadMode << endl;

    // Fork a child to validate the CSV batch.
    cout << "========== PREFLIGHT ==========" << endl;

    pid_t preflightPid = fork();

    if (preflightPid < 0) {
        cerr << "Manager error: fork failed for preflight: "
             << strerror(errno) << endl;
        return 1;
    }

    if (preflightPid == 0) {
        cout << "Preflight child PID: " << getpid() << endl;
        cout << "Preflight child PPID: " << getppid() << endl;

        int validationResult = validateBatch(batchFile);
        _exit(validationResult);
    }

    cout << "Preflight child PID: " << preflightPid << endl;

    int preflightResult = waitForChild(preflightPid, "Preflight child");

    if (preflightResult != 0) {
        cerr << "Preflight failed. Manager stopped: "
             << "Batch input is unusable." << endl;
        return preflightResult;
    }

    // Fork a child to execute the worker.
    cout << "========== WORKER ==========" << endl;

    pid_t workerPid = fork();

    if (workerPid < 0) {
        cerr << "Manager error: fork failed for worker: "
             << strerror(errno) << endl;
        return 1;
    }

    if (workerPid == 0) {
        cout << "Worker child PID: " << getpid() << endl;
        cout << "Worker child PPID: " << getppid() << endl;

        // The manager must run with os_helper as its working directory.
        execl("./worker", "./worker",
              batchFile.c_str(),
              threadMode.c_str(),
              static_cast<char*>(nullptr));

        cerr << "Manager error: Could not execute ./worker: "
             << strerror(errno) << endl;
        _exit(127);
    }

    cout << "Worker child PID: " << workerPid << endl;

    int workerResult = waitForChild(workerPid, "Worker child");

    cout << "========== MANAGER END ==========" << endl;
    cout << "Worker exit code: " << workerResult << endl;

    return workerResult;
}
# Campus Canteen Preorders and Pickup

## 1. Configure the database

Update the database credentials in `app.py` to match your MySQL setup:

```python
DB_CONFIG = {
    "host": "localhost",
    "user": "<DB_USER>",
    "password": "<DB_PASSWORD>",
    "database": "canteen_db",
}
```

Start MySQL:

```bash
sudo service mysql start
```

Create the database and user (replace the placeholders):

```bash
sudo mysql
```

```sql
CREATE DATABASE canteen_db;
CREATE USER '<DB_USER>'@'localhost' IDENTIFIED BY '<DB_PASSWORD>';
GRANT ALL PRIVILEGES ON canteen_db.* TO '<DB_USER>'@'localhost';
FLUSH PRIVILEGES;
EXIT;
```

Create the tables and load the supplied seed data. Replace the filenames below with the actual schema and seed SQL filenames:

```bash
mysql -u <DB_USER> -p canteen_db < <SCHEMA_FILE>.sql
mysql -u <DB_USER> -p canteen_db < <SEED_FILE>.sql
```

## 2. Install Python dependencies

From the project directory:

```bash
cd ~/canteen_project
python3 -m venv venv
source venv/bin/activate
pip install Flask mysql-connector-python posix-ipc
```

## 3. Compile the OS helpers

```bash
cd ~/canteen_project/os_helper
g++ manager.cpp -o manager -pthread
g++ worker.cpp -o worker -pthread
```

## 4. Run the app

In Terminal 1:

```bash
cd ~/canteen_project
source venv/bin/activate
PORT=5000 python app.py
```

Open the app at [http://localhost:5000](http://localhost:5000).

## 5. Launch a second instance

In Terminal 2, use the same project, virtual environment, database, and shared semaphore, but a different port:

```bash
cd ~/canteen_project
source venv/bin/activate
PORT=5001 python app.py
```

Open the second instance at [http://localhost:5001](http://localhost:5001).

For the Task 6 overlap test only, a temporary delay can be enabled in both terminals:

```bash
TEST_SEMAPHORE_DELAY=5 PORT=5000 python app.py
```

```bash
TEST_SEMAPHORE_DELAY=5 PORT=5001 python app.py
```

Stop the servers with `Ctrl+C`. Run them without `TEST_SEMAPHORE_DELAY` after the overlap test.

---

**This project is by Faizan Mahmood (26I-8852).**

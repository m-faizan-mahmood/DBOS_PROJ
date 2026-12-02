
import csv
import os
import mysql.connector

# Folder containing the seven supplied CSV files
CSV_FOLDER = "CSV_Files"

# MySQL connection
connection = mysql.connector.connect(
    host="localhost",
    user="canteen",
    password="canteen_pw",
    database="canteen_db"
)

# Import order: parent tables before dependent tables
files = [
    ("students.csv", "Students",
     ["student_id", "student_name", "roll_number"]),

    ("categories.csv", "Categories",
     ["category_id", "category_name"]),

    ("menu_items.csv", "MenuItems",
     ["item_id", "item_name", "category_id", "current_price"]),

    ("pickup_slots.csv", "PickupSlots",
     ["slot_id", "service_date", "start_time", "end_time"]),

    ("slot_stock.csv", "SlotStock",
     ["slot_id", "item_id", "opening_quantity", "available_quantity"]),

    ("orders.csv", "Orders",
     ["order_id", "student_id", "slot_id", "placed_at", "status"]),

    ("order_items.csv", "OrderItems",
     ["order_id", "line_no", "item_id", "quantity", "unit_price"])
]

cursor = connection.cursor()

try:
    # Check that the database is empty before importing
    tables = [
        "Students", "Categories", "MenuItems",
        "PickupSlots", "SlotStock", "Orders", "OrderItems"
    ]

    for table in tables:
        cursor.execute(f"SELECT COUNT(*) FROM {table}")
        count = cursor.fetchone()[0]

        if count != 0:
            raise Exception(
                f"{table} is not empty. Import stopped to avoid duplicates."
            )

    # Import all seven CSV files in one transaction
    for filename, table, columns in files:

        path = os.path.join(CSV_FOLDER, filename)

        with open(path, newline="", encoding="utf-8-sig") as file:
            reader = csv.DictReader(file)

            # Check the CSV headers
            if reader.fieldnames != columns:
                raise Exception(
                    f"Unexpected columns in {filename}: {reader.fieldnames}"
                )

            rows = [
                tuple(row[column] for column in columns)
                for row in reader
            ]

        placeholders = ", ".join(["%s"] * len(columns))
        column_names = ", ".join(f"`{column}`" for column in columns)

        sql = (
            f"INSERT INTO `{table}` ({column_names}) "
            f"VALUES ({placeholders})"
        )

        cursor.executemany(sql, rows)

        print(f"{table}: {cursor.rowcount} records imported")

    # Save all imports together
    connection.commit()

    print("\nAll seven CSV files imported successfully!")

except Exception as error:
    connection.rollback()
    print("\nImport failed:", error)
    print("All changes have been rolled back.")

finally:
    cursor.close()
    connection.close()

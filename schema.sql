CREATE DATABASE IF NOT EXISTS canteen_db;

USE canteen_db;

-- 1. Students
CREATE TABLE Students (
    student_id VARCHAR(20) PRIMARY KEY,
    student_name VARCHAR(100) NOT NULL,
    roll_number VARCHAR(30) NOT NULL UNIQUE
);


-- 2. Categories
CREATE TABLE Categories (
    category_id INT PRIMARY KEY,
    category_name VARCHAR(50) NOT NULL UNIQUE
);



-- 3. Menu Items
CREATE TABLE MenuItems (
    item_id INT PRIMARY KEY,
    item_name VARCHAR(100) NOT NULL,
    category_id INT NOT NULL,
    current_price DECIMAL(10,2) NOT NULL,

    FOREIGN KEY (category_id)
        REFERENCES Categories(category_id),

    CHECK (current_price >= 0)
);

-- 4. Pickup Slots
CREATE TABLE PickupSlots (
    slot_id INT PRIMARY KEY,
    service_date DATE NOT NULL,
    start_time TIME NOT NULL,
    end_time TIME NOT NULL,

    CHECK (end_time > start_time)
);

-- 5. Slot Stock
CREATE TABLE SlotStock (
    slot_id INT NOT NULL,
    item_id INT NOT NULL,
    opening_quantity INT NOT NULL,
    available_quantity INT NOT NULL,

    PRIMARY KEY (slot_id, item_id),

    FOREIGN KEY (slot_id)
        REFERENCES PickupSlots(slot_id),

    FOREIGN KEY (item_id)
        REFERENCES MenuItems(item_id),

    CHECK (opening_quantity >= 0),
    CHECK (available_quantity >= 0),
    CHECK (available_quantity <= opening_quantity)
);

-- 6. Orders
CREATE TABLE Orders (
    order_id INT PRIMARY KEY,
    student_id VARCHAR(20) NOT NULL,
    slot_id INT NOT NULL,
    placed_at DATETIME NOT NULL,
    status VARCHAR(20) NOT NULL,

    FOREIGN KEY (student_id)
        REFERENCES Students(student_id),

    FOREIGN KEY (slot_id)
        REFERENCES PickupSlots(slot_id),

    CHECK (status IN (
        'ready',
        'collected',
        'cancelled',
        'confirmed'
    ))
);

-- 7. Order Items
CREATE TABLE OrderItems (
    order_id INT NOT NULL,
    line_no INT NOT NULL,
    item_id INT NOT NULL,
    quantity INT NOT NULL,
    unit_price DECIMAL(10,2) NOT NULL,

    PRIMARY KEY (order_id, line_no),

    FOREIGN KEY (order_id)
        REFERENCES Orders(order_id),

    FOREIGN KEY (item_id)
        REFERENCES MenuItems(item_id),

    CHECK (quantity > 0),
    CHECK (unit_price >= 0)
);
-- 1. Basic retrieval: menu items, prices, and available quantity for one pickup slot.

SELECT m.item_name, m.current_price, ss.available_quantity
FROM MenuItems AS m
JOIN SlotStock AS ss ON ss.item_id = m.item_id
WHERE ss.slot_id = 1
ORDER BY m.item_name;



-- 2. Joins: each order with its student, pickup slot, and status.
SELECT o.order_id, s.student_name, o.slot_id, o.status
FROM Orders AS o
JOIN Students AS s ON s.student_id = o.student_id
ORDER BY o.order_id;

-- 3. GROUP BY and COUNT: number of orders in each status.
SELECT status, COUNT(*) AS order_count
FROM Orders
GROUP BY status
ORDER BY status;

-- 4. SUM: total value for each noncancelled order.
SELECT o.order_id,
       SUM(oi.quantity * oi.unit_price) AS order_total
FROM Orders AS o
JOIN OrderItems AS oi ON oi.order_id = o.order_id
WHERE o.status <> 'cancelled'
GROUP BY o.order_id
ORDER BY o.order_id;

-- 5. HAVING and aggregate: menu items with more than two portions
-- across noncancelled orders.
SELECT m.item_name, SUM(oi.quantity) AS summed_quantity
FROM MenuItems AS m
JOIN OrderItems AS oi ON oi.item_id = m.item_id
JOIN Orders AS o ON o.order_id = oi.order_id
WHERE o.status <> 'cancelled'
GROUP BY m.item_id, m.item_name
HAVING SUM(oi.quantity) > 2
ORDER BY summed_quantity DESC, m.item_name;

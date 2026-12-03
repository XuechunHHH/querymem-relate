CREATE TABLE orders(id INTEGER PRIMARY KEY, customer TEXT, qty INTEGER, boxes INTEGER, price REAL);
INSERT INTO orders VALUES
  (1, 'Alice', 7, 2, 9.99),
  (2, 'alan', 9, 4, 3.50),
  (3, 'Bob', 5, 0, 12.75),
  (4, 'ÉLODIE', 3, 2, 7.25);

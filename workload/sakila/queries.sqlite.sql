-- Store reports an analyst runs on the Sakila DVD rental store, in SQLite.
-- A held-out workload: written once before the first eval run, after the seed knowledge, and not
-- tuned to the results (see LLD-08).
-- Each query: a `-- name:` line, an `-- intent:` line, then the SQL ending with `;`.

-- name: rentals_per_month
-- intent: number of rentals in each month
SELECT strftime('%Y-%m', rental_date) AS month, COUNT(*) AS rentals
FROM rental GROUP BY month ORDER BY month;

-- name: top_customers_by_payments
-- intent: the ten customers who paid the most
SELECT c.customer_id, c.first_name || ' ' || c.last_name AS name, SUM(p.amount) AS total
FROM customer c JOIN payment p ON p.customer_id = c.customer_id
GROUP BY c.customer_id ORDER BY total DESC, c.customer_id LIMIT 10;

-- name: films_per_category
-- intent: number of films in each category
SELECT c.name, COUNT(*) AS films
FROM category c JOIN film_category fc ON fc.category_id = c.category_id
GROUP BY c.name ORDER BY c.name;

-- name: late_returns_by_customer
-- intent: the ten customers with the most rentals kept longer than the film's rental duration
SELECT c.customer_id, c.first_name || ' ' || c.last_name AS name, COUNT(*) AS late_rentals
FROM rental r
JOIN inventory i ON i.inventory_id = r.inventory_id
JOIN film f ON f.film_id = i.film_id
JOIN customer c ON c.customer_id = r.customer_id
WHERE julianday(r.return_date) - julianday(r.rental_date) > f.rental_duration
GROUP BY c.customer_id ORDER BY late_rentals DESC, c.customer_id LIMIT 10;

-- name: revenue_by_store
-- intent: total payments taken by each store's staff
SELECT s.store_id, SUM(p.amount) AS revenue
FROM payment p JOIN staff s ON s.staff_id = p.staff_id
GROUP BY s.store_id ORDER BY s.store_id;

-- name: revenue_by_staff
-- intent: payments taken and revenue per staff member
SELECT s.first_name || ' ' || s.last_name AS staff, COUNT(*) AS payments, SUM(p.amount) AS revenue
FROM payment p JOIN staff s ON s.staff_id = p.staff_id
GROUP BY s.staff_id, s.first_name, s.last_name ORDER BY revenue DESC, s.staff_id;

-- name: top_actors_by_films
-- intent: the ten actors who appear in the most films
SELECT a.first_name, a.last_name, COUNT(*) AS films
FROM actor a JOIN film_actor fa ON fa.actor_id = a.actor_id
GROUP BY a.actor_id, a.first_name, a.last_name
ORDER BY films DESC, a.last_name, a.first_name, a.actor_id LIMIT 10;

-- name: titles_with_love
-- intent: films with love in the title, any case
SELECT title FROM film WHERE title LIKE '%love%' ORDER BY title;

-- name: descriptions_canadian_rockies
-- intent: films whose description is set in the Canadian Rockies, any case
SELECT title, rating FROM film WHERE description LIKE '%canadian rockies%' ORDER BY title;

-- name: avg_rental_rate_by_rating
-- intent: film count and average rental rate per rating, rounded to cents
SELECT rating, COUNT(*) AS films, ROUND(AVG(rental_rate), 2) AS avg_rate
FROM film GROUP BY rating ORDER BY rating;

-- name: avg_length_whole_minutes_by_category
-- intent: average film length per category, in whole minutes
SELECT c.name, SUM(f.length) / COUNT(*) AS avg_minutes
FROM film f
JOIN film_category fc ON fc.film_id = f.film_id
JOIN category c ON c.category_id = fc.category_id
GROUP BY c.name ORDER BY c.name;

-- name: trailer_share_percent_by_rating
-- intent: whole percentage of films with trailers, per rating
SELECT rating, 100 * SUM(CASE WHEN special_features LIKE '%Trailers%' THEN 1 ELSE 0 END) / COUNT(*) AS pct_with_trailers
FROM film GROUP BY rating ORDER BY rating;

-- name: customer_mailing_names
-- intent: capitalized names and lower-case emails of store 2 customers, by last name
SELECT upper(substr(first_name, 1, 1)) || lower(substr(first_name, 2)) || ' ' ||
       upper(substr(last_name, 1, 1)) || lower(substr(last_name, 2)) AS name,
       lower(email) AS email
FROM customer WHERE store_id = 2 ORDER BY last_name, first_name LIMIT 15;

-- name: customers_by_last_name
-- intent: the first twenty customers in last-name order
SELECT last_name, first_name FROM customer ORDER BY last_name, first_name LIMIT 20;

-- name: actor_film_titles
-- intent: comma-separated film titles for the first five actors, titles in order
SELECT a.actor_id, a.first_name || ' ' || a.last_name AS actor, group_concat(t.title, ', ') AS films
FROM actor a
JOIN (SELECT fa.actor_id, f.title FROM film_actor fa JOIN film f ON f.film_id = fa.film_id ORDER BY f.title) t
  ON t.actor_id = a.actor_id
WHERE a.actor_id <= 5
GROUP BY a.actor_id ORDER BY a.actor_id;

-- name: addresses_missing_postal_code
-- intent: addresses with no postal code, blanks filled in
SELECT address_id, address, COALESCE(address2, '') AS address2, COALESCE(postal_code, '(none)') AS postal_code
FROM address WHERE postal_code IS NULL OR postal_code = '' ORDER BY address_id;

-- name: top_payments_per_customer
-- intent: the three biggest payments of each of the first three customers
SELECT customer_id, payment_id, amount, rn
FROM (SELECT customer_id, payment_id, amount,
             ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY amount DESC, payment_id) AS rn
      FROM payment WHERE customer_id <= 3)
WHERE rn <= 3 ORDER BY customer_id, rn;

-- name: daily_revenue_running_total
-- intent: revenue per day and the running total, first ten days
SELECT day, revenue, SUM(revenue) OVER (ORDER BY day) AS running_total
FROM (SELECT date(payment_date) AS day, SUM(amount) AS revenue FROM payment GROUP BY day)
ORDER BY day LIMIT 10;

-- name: avg_rental_days_by_category
-- intent: average days a rental is kept, per category, rounded to 2 places
SELECT c.name, ROUND(AVG(julianday(r.return_date) - julianday(r.rental_date)), 2) AS avg_days
FROM rental r
JOIN inventory i ON i.inventory_id = r.inventory_id
JOIN film_category fc ON fc.film_id = i.film_id
JOIN category c ON c.category_id = fc.category_id
WHERE r.return_date IS NOT NULL
GROUP BY c.name ORDER BY c.name;

-- name: customer_rental_span
-- intent: the ten customers with the longest time between their first and last rental
SELECT customer_id, MIN(rental_date) AS first_rental, MAX(rental_date) AS last_rental,
       CAST(julianday(MAX(rental_date)) - julianday(MIN(rental_date)) AS INTEGER) AS span_days
FROM rental GROUP BY customer_id ORDER BY span_days DESC, customer_id LIMIT 10;

-- name: rentals_by_weekday
-- intent: number of rentals per day of the week, Sunday first
SELECT CAST(strftime('%w', rental_date) AS INTEGER) AS weekday, COUNT(*) AS rentals
FROM rental GROUP BY weekday ORDER BY weekday;

-- name: active_customers_by_store
-- intent: number of active customers in each store
SELECT store_id, COUNT(*) AS active_customers FROM customer WHERE active = 1
GROUP BY store_id ORDER BY store_id;

-- name: unreturned_by_store
-- intent: rentals not yet returned, per store
SELECT i.store_id, COUNT(*) AS unreturned
FROM rental r JOIN inventory i ON i.inventory_id = r.inventory_id
WHERE r.return_date IS NULL GROUP BY i.store_id ORDER BY i.store_id;

-- name: films_never_rented
-- intent: films in stock that nobody has rented
SELECT f.title FROM film f
WHERE EXISTS (SELECT 1 FROM inventory i WHERE i.film_id = f.film_id)
  AND NOT EXISTS (SELECT 1 FROM inventory i JOIN rental r ON r.inventory_id = i.inventory_id WHERE i.film_id = f.film_id)
ORDER BY f.title;

-- name: films_not_in_inventory
-- intent: films with no copy in any store
SELECT title FROM film WHERE film_id NOT IN (SELECT film_id FROM inventory) ORDER BY title;

-- name: category_revenue_share
-- intent: revenue per category and its percentage of all category revenue
SELECT c.name, SUM(p.amount) AS revenue,
       ROUND(100.0 * SUM(p.amount) / SUM(SUM(p.amount)) OVER (), 2) AS share_percent
FROM payment p
JOIN rental r ON r.rental_id = p.rental_id
JOIN inventory i ON i.inventory_id = r.inventory_id
JOIN film_category fc ON fc.film_id = i.film_id
JOIN category c ON c.category_id = fc.category_id
GROUP BY c.name ORDER BY revenue DESC, c.name;

-- name: monthly_payment_stats
-- intent: payments, revenue, and average payment per month
SELECT strftime('%Y-%m', payment_date) AS month, COUNT(*) AS payments, SUM(amount) AS revenue,
       ROUND(AVG(amount), 2) AS avg_payment
FROM payment GROUP BY month ORDER BY month;

-- name: customers_per_country
-- intent: the ten countries with the most customers
SELECT co.country, COUNT(*) AS customers
FROM customer cu
JOIN address a ON a.address_id = cu.address_id
JOIN city ci ON ci.city_id = a.city_id
JOIN country co ON co.country_id = ci.country_id
GROUP BY co.country ORDER BY customers DESC, co.country LIMIT 10;

-- name: rate_per_rental_day
-- intent: the ten films with the highest rental rate per day of rental, rounded to cents
SELECT title, rental_rate, rental_duration, ROUND(rental_rate / rental_duration, 2) AS rate_per_day
FROM film ORDER BY rate_per_day DESC, title LIMIT 10;

-- name: films_per_language
-- intent: number of films in each language, including languages with none
SELECT l.name, COUNT(f.film_id) AS films
FROM language l LEFT JOIN film f ON f.language_id = l.language_id
GROUP BY l.name ORDER BY l.name;

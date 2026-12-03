-- Store reports an analyst runs on the Chinook music store, in PostgreSQL.
-- Same intents as queries.sqlite.sql, written in Postgres style.
-- Written once before the first eval run and not tuned to the results (see LLD-03).

-- name: revenue_by_country
-- intent: total sales per billing country, biggest first
SELECT billing_country, SUM(total) AS revenue FROM invoice GROUP BY billing_country ORDER BY revenue DESC, billing_country;

-- name: top_artists_by_tracks
-- intent: the ten artists with the most tracks
SELECT ar.name, COUNT(*) AS tracks
FROM artist ar JOIN album al ON al.artist_id = ar.artist_id JOIN track t ON t.album_id = al.album_id
GROUP BY ar.name ORDER BY tracks DESC, ar.name LIMIT 10;

-- name: track_minutes
-- intent: whole minutes per track on the first album
SELECT name, milliseconds / 60000 AS minutes FROM track WHERE album_id = 1 ORDER BY track_id;

-- name: avg_minutes_by_genre
-- intent: average track length per genre, in minutes
SELECT g.name, ROUND(AVG(t.milliseconds) / 60000, 2) AS avg_minutes
FROM track t JOIN genre g ON g.genre_id = t.genre_id GROUP BY g.name ORDER BY g.name;

-- name: customers_last_name_g
-- intent: customers whose last name starts with g
SELECT first_name, last_name FROM customer WHERE last_name ILIKE 'g%' ORDER BY last_name, first_name;

-- name: brazil_customer_names
-- intent: full names and companies of customers in Brazil
SELECT first_name || ' ' || last_name AS name, company FROM customer WHERE country = 'Brazil' ORDER BY name;

-- name: usa_customers_company
-- intent: US customers with their company, or n/a
SELECT first_name, last_name, COALESCE(company, 'n/a') AS company FROM customer WHERE country = 'USA' ORDER BY last_name;

-- name: sales_by_year
-- intent: total sales per year
SELECT EXTRACT(YEAR FROM invoice_date) AS year, SUM(total) AS sales FROM invoice GROUP BY 1 ORDER BY 1;

-- name: invoices_per_month_2010
-- intent: number of invoices per month in 2010
SELECT date_trunc('month', invoice_date) AS month, COUNT(*) AS invoices
FROM invoice WHERE EXTRACT(YEAR FROM invoice_date) = 2010 GROUP BY 1 ORDER BY 1;

-- name: rounded_invoice_totals
-- intent: invoice totals for customer 1, rounded to whole dollars
SELECT invoice_id, ROUND(total) AS dollars FROM invoice WHERE customer_id = 1 ORDER BY invoice_id;

-- name: price_in_cents
-- intent: unit price in cents for the first tracks
SELECT name, CAST(unit_price * 100 AS INTEGER) AS cents FROM track WHERE track_id <= 5 ORDER BY track_id;

-- name: cities_upper
-- intent: customer cities in capitals for a mailing label
SELECT DISTINCT UPPER(city) AS city FROM customer ORDER BY city;

-- name: employee_age
-- intent: how old each employee is on 2026-01-01
SELECT last_name, age(DATE '2026-01-01', birth_date) AS age FROM employee ORDER BY last_name;

-- name: tracks_ten_minutes_or_longer
-- intent: number of tracks of ten minutes or more
SELECT COUNT(*) AS tracks FROM track WHERE milliseconds / 1000 / 60 >= 10;

-- name: genre_share_percent
-- intent: share of the catalog per genre, as a whole percent
SELECT g.name, COUNT(*) * 100 / (SELECT COUNT(*) FROM track) AS pct
FROM track t JOIN genre g ON g.genre_id = t.genre_id GROUP BY g.name ORDER BY g.name;

-- name: customer_spend_rank
-- intent: rank customers by total spend
SELECT customer_id, SUM(total) AS spend, RANK() OVER (ORDER BY SUM(total) DESC) AS rnk
FROM invoice GROUP BY customer_id ORDER BY rnk, customer_id;

-- name: playlist_sizes
-- intent: number of tracks in each playlist, alphabetical
SELECT p.name, COUNT(pt.track_id) AS tracks
FROM playlist p LEFT JOIN playlist_track pt ON pt.playlist_id = p.playlist_id
GROUP BY p.playlist_id, p.name ORDER BY p.name, p.playlist_id;

-- name: tracks_without_composer
-- intent: number of tracks with no composer
SELECT COUNT(*) AS tracks FROM track WHERE composer IS NULL;

-- name: sales_for_missing_country
-- intent: total sales for a country with no invoices (should be zero)
SELECT COALESCE(SUM(total), 0) AS sales FROM invoice WHERE billing_country = 'Atlantis';

-- name: audio_media_types
-- intent: media types that are audio
SELECT name FROM media_type WHERE name ILIKE '%audio%' ORDER BY media_type_id;

-- name: artists_named_the
-- intent: artists whose name starts with "the ", alphabetical
SELECT name FROM artist WHERE name ILIKE 'the %' ORDER BY name;

-- name: short_album_titles
-- intent: first ten characters of the first album titles
SELECT album_id, substring(title from 1 for 10) AS short FROM album WHERE album_id <= 5 ORDER BY album_id;

-- name: avg_invoice_by_country
-- intent: average invoice per country, two decimals
SELECT billing_country, ROUND(AVG(total), 2) AS avg_total FROM invoice GROUP BY billing_country ORDER BY billing_country;

-- name: track_size_mb
-- intent: whole megabytes per track for the first tracks
SELECT name, bytes / 1048576 AS mb FROM track WHERE track_id <= 10 ORDER BY track_id;

-- name: long_or_short
-- intent: label the first tracks as long or short
SELECT name, CASE WHEN milliseconds > 300000 THEN 'long' ELSE 'short' END AS length FROM track WHERE track_id <= 10 ORDER BY track_id;

-- name: invoice_dates
-- intent: the date part of the first invoices
SELECT invoice_id, invoice_date::date AS day FROM invoice WHERE invoice_id <= 3 ORDER BY invoice_id;

-- name: customers_per_support_rep
-- intent: number of customers each employee supports
SELECT e.last_name, COUNT(c.customer_id) AS customers
FROM employee e LEFT JOIN customer c ON c.support_rep_id = e.employee_id
GROUP BY e.employee_id, e.last_name ORDER BY e.employee_id;

-- name: price_range
-- intent: cheapest and most expensive unit price
SELECT MIN(unit_price) AS low, MAX(unit_price) AS high FROM track;

-- name: media_type_share
-- intent: percent of tracks per media type, one decimal
SELECT m.name, ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct
FROM track t JOIN media_type m ON m.media_type_id = t.media_type_id GROUP BY m.name ORDER BY m.name;

-- name: customers_city_search
-- intent: customers in a city containing "são", for a support lookup
SELECT first_name, last_name, city FROM customer WHERE city ILIKE '%são%' ORDER BY customer_id;

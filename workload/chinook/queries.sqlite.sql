-- Store reports an analyst runs on the Chinook music store, in SQLite.
-- Written once before the first eval run and not tuned to the results (see LLD-03).
-- Each query: a `-- name:` line, an `-- intent:` line, then the SQL ending with `;`.

-- name: revenue_by_country
-- intent: total sales per billing country, biggest first
SELECT BillingCountry, SUM(Total) AS revenue FROM Invoice GROUP BY BillingCountry ORDER BY revenue DESC, BillingCountry;

-- name: top_artists_by_tracks
-- intent: the ten artists with the most tracks
SELECT ar.Name, COUNT(*) AS tracks
FROM Artist ar JOIN Album al ON al.ArtistId = ar.ArtistId JOIN Track t ON t.AlbumId = al.AlbumId
GROUP BY ar.Name ORDER BY tracks DESC, ar.Name LIMIT 10;

-- name: track_minutes
-- intent: whole minutes per track on the first album
SELECT Name, Milliseconds / 60000 AS minutes FROM Track WHERE AlbumId = 1 ORDER BY TrackId;

-- name: avg_minutes_by_genre
-- intent: average track length per genre, in minutes
SELECT g.Name, ROUND(AVG(t.Milliseconds) / 60000.0, 2) AS avg_minutes
FROM Track t JOIN Genre g ON g.GenreId = t.GenreId GROUP BY g.Name ORDER BY g.Name;

-- name: customers_last_name_g
-- intent: customers whose last name starts with g
SELECT FirstName, LastName FROM Customer WHERE LastName LIKE 'g%' ORDER BY LastName, FirstName;

-- name: brazil_customer_names
-- intent: full names and companies of customers in Brazil
SELECT FirstName || ' ' || LastName AS name, Company FROM Customer WHERE Country = 'Brazil' ORDER BY name;

-- name: usa_customers_company
-- intent: US customers with their company, or n/a
SELECT FirstName, LastName, COALESCE(Company, 'n/a') AS company FROM Customer WHERE Country = 'USA' ORDER BY LastName;

-- name: sales_by_year
-- intent: total sales per year
SELECT strftime('%Y', InvoiceDate) AS year, SUM(Total) AS sales FROM Invoice GROUP BY year ORDER BY year;

-- name: invoices_per_month_2010
-- intent: number of invoices per month in 2010
SELECT strftime('%m', InvoiceDate) AS month, COUNT(*) AS invoices
FROM Invoice WHERE strftime('%Y', InvoiceDate) = '2010' GROUP BY month ORDER BY month;

-- name: rounded_invoice_totals
-- intent: invoice totals for customer 1, rounded to whole dollars
SELECT InvoiceId, ROUND(Total) AS dollars FROM Invoice WHERE CustomerId = 1 ORDER BY InvoiceId;

-- name: price_in_cents
-- intent: unit price in cents for the first tracks
SELECT Name, CAST(UnitPrice * 100 AS INTEGER) AS cents FROM Track WHERE TrackId <= 5 ORDER BY TrackId;

-- name: cities_upper
-- intent: customer cities in capitals for a mailing label
SELECT DISTINCT UPPER(City) AS city FROM Customer ORDER BY city;

-- name: employee_age_days
-- intent: how many days old each employee is on 2026-01-01
SELECT LastName, julianday('2026-01-01') - julianday(BirthDate) AS days FROM Employee ORDER BY LastName;

-- name: tracks_ten_minutes_or_longer
-- intent: number of tracks of ten minutes or more
SELECT COUNT(*) AS tracks FROM Track WHERE Milliseconds / 1000 / 60 >= 10;

-- name: genre_share_percent
-- intent: share of the catalog per genre, as a whole percent
SELECT g.Name, COUNT(*) * 100 / (SELECT COUNT(*) FROM Track) AS pct
FROM Track t JOIN Genre g ON g.GenreId = t.GenreId GROUP BY g.Name ORDER BY g.Name;

-- name: customer_spend_rank
-- intent: rank customers by total spend
SELECT CustomerId, SUM(Total) AS spend, RANK() OVER (ORDER BY SUM(Total) DESC) AS rnk
FROM Invoice GROUP BY CustomerId ORDER BY rnk, CustomerId;

-- name: playlist_sizes
-- intent: number of tracks in each playlist
SELECT p.Name, COUNT(pt.TrackId) AS tracks
FROM Playlist p LEFT JOIN PlaylistTrack pt ON pt.PlaylistId = p.PlaylistId
GROUP BY p.PlaylistId, p.Name ORDER BY p.PlaylistId;

-- name: tracks_without_composer
-- intent: number of tracks with no composer
SELECT COUNT(*) AS tracks FROM Track WHERE Composer IS NULL;

-- name: sales_for_missing_country
-- intent: total sales for a country with no invoices (should be zero)
SELECT total(Total) AS sales FROM Invoice WHERE BillingCountry = 'Atlantis';

-- name: audio_media_types
-- intent: media types that are audio
SELECT Name FROM MediaType WHERE Name LIKE '%audio%' ORDER BY MediaTypeId;

-- name: artists_named_the
-- intent: artists whose name starts with "the "
SELECT Name FROM Artist WHERE Name LIKE 'the %' ORDER BY ArtistId;

-- name: short_album_titles
-- intent: first ten characters of the first album titles
SELECT AlbumId, substr(Title, 1, 10) AS short FROM Album WHERE AlbumId <= 5 ORDER BY AlbumId;

-- name: avg_invoice_by_country
-- intent: average invoice per country, two decimals
SELECT BillingCountry, ROUND(AVG(Total), 2) AS avg_total FROM Invoice GROUP BY BillingCountry ORDER BY BillingCountry;

-- name: track_size_mb
-- intent: whole megabytes per track for the first tracks
SELECT Name, Bytes / 1048576 AS mb FROM Track WHERE TrackId <= 10 ORDER BY TrackId;

-- name: long_or_short
-- intent: label the first tracks as long or short
SELECT Name, iif(Milliseconds > 300000, 'long', 'short') AS length FROM Track WHERE TrackId <= 10 ORDER BY TrackId;

-- name: invoice_dates
-- intent: the date part of the first invoices
SELECT InvoiceId, date(InvoiceDate) AS day FROM Invoice WHERE InvoiceId <= 3 ORDER BY InvoiceId;

-- name: customers_per_support_rep
-- intent: number of customers each employee supports
SELECT e.LastName, COUNT(c.CustomerId) AS customers
FROM Employee e LEFT JOIN Customer c ON c.SupportRepId = e.EmployeeId
GROUP BY e.EmployeeId, e.LastName ORDER BY e.EmployeeId;

-- name: price_range
-- intent: cheapest and most expensive unit price
SELECT MIN(UnitPrice) AS low, MAX(UnitPrice) AS high FROM Track;

-- name: media_type_share
-- intent: percent of tracks per media type, one decimal
SELECT m.Name, ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM Track), 1) AS pct
FROM Track t JOIN MediaType m ON m.MediaTypeId = t.MediaTypeId GROUP BY m.Name ORDER BY m.Name;

-- name: customers_city_search
-- intent: customers in a city containing "sao", for a support lookup
SELECT FirstName, LastName, City FROM Customer WHERE City LIKE '%são%' ORDER BY CustomerId;

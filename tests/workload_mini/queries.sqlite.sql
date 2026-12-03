-- name: count_tracks
-- intent: how many tracks
SELECT COUNT(*) FROM Track;

-- name: minutes
-- intent: whole minutes per track
SELECT Name, Milliseconds / 60000 AS minutes FROM Track ORDER BY TrackId;

-- name: names_a_ci
-- intent: names starting with a, any case
SELECT Name FROM Track WHERE Name LIKE 'a%' ORDER BY TrackId;

-- name: bad
-- intent: reads a table that does not exist
SELECT * FROM Nope;

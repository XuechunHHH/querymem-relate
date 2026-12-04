"""Ready-to-run queries on the Chinook database, shared by `querymem try` and the browser playground.

Each one has a single value to change, so a reader can see what moves the result. `{value}` in the
SQL is replaced by it as written.
"""

from __future__ import annotations

EXAMPLES = [
    {
        "id": "like-search",
        "title": "Case-insensitive search",
        "shows": "SQLite LIKE ignores case. Plain transpile keeps LIKE, so DuckDB finds no one. A verified rule rewrites it to ILIKE.",
        "sql": "SELECT FirstName, LastName FROM Customer WHERE LastName LIKE '{value}' ORDER BY LastName, FirstName",
        "value": "g%",
        "try": "Try 's%' (lowercase), then 'S%': only lowercase breaks plain transpile.",
    },
    {
        "id": "accent",
        "title": "An accented capital",
        "shows": "The counterexample from the story. In step 1 the trusted rule gets it wrong; in step 3 the replacement gets it right.",
        "sql": "SELECT '{value}' LIKE 'é' AS matches",
        "value": "É",
        "try": "Try 'E' (plain ASCII), then switch the graph state above.",
    },
    {
        "id": "whole-minutes",
        "title": "Integer division",
        "shows": "SQLite divides two integers as integers. DuckDB returns a fraction. QueryMem's typed conversion keeps whole minutes.",
        "sql": "SELECT Name, Milliseconds / {value} AS minutes FROM Track ORDER BY TrackId LIMIT 5",
        "value": "60000",
        "try": "Try 1000 for whole seconds.",
    },
    {
        "id": "cast-truncate",
        "title": "Casting a price to an integer",
        "shows": "SQLite truncates 3.98 to 3. DuckDB rounds it to 4. A verified rule truncates first.",
        "sql": "SELECT InvoiceId, Total, CAST(Total * {value} AS INTEGER) AS whole FROM Invoice ORDER BY InvoiceId LIMIT 5",
        "value": "1",
        "try": "Try 10 or 0.5.",
    },
    {
        "id": "days-between",
        "title": "Days between two dates",
        "shows": "DuckDB has no julianday(). Plain transpile fails; a verified rule computes it from the epoch.",
        "sql": "SELECT julianday('{value}') - julianday('2009-01-01') AS days",
        "value": "2009-03-01",
        "try": "Try a leap day, '2012-03-01'.",
    },
    {
        "id": "group-by-key",
        "title": "Grouping by a primary key",
        "shows": "SQLite accepts a column that is not grouped when the table is grouped by its key. DuckDB rejects it. A verified rule wraps it in any_value().",
        "sql": "SELECT c.CustomerId, c.FirstName, c.LastName, SUM(i.Total) AS spent FROM Customer c JOIN Invoice i ON i.CustomerId = c.CustomerId GROUP BY c.CustomerId ORDER BY spent DESC, c.CustomerId LIMIT {value}",
        "value": "5",
        "try": "Try 3, or group by c.Country instead and see the rule stay silent.",
    },
    {
        "id": "total-sum",
        "title": "total() versus sum()",
        "shows": "SQLite total() returns 0.0 for no rows. DuckDB has no total(). A verified rule writes coalesce(sum(x), 0.0).",
        "sql": "SELECT total(Total) AS revenue FROM Invoice WHERE BillingCountry = '{value}'",
        "value": "Canada",
        "try": "Try 'Atlantis', a country with no invoices.",
    },
    {
        "id": "upper-unicode",
        "title": "Upper-casing non-ASCII text",
        "shows": "SQLite upper() changes ASCII letters only. DuckDB changes every letter. No rewrite is safe, so QueryMem warns with a confirmed trap.",
        "sql": "SELECT upper('{value}') AS shout",
        "value": "café",
        "try": "Try 'cafe' (ASCII only).",
    },
]


def find(example_id: str) -> dict | None:
    return next((e for e in EXAMPLES if e["id"] == example_id), None)


def render(example: dict, value: str | None = None) -> str:
    return example["sql"].replace("{value}", example["value"] if value is None else value)

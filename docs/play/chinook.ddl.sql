/* ******************************************************************************
   Create Tables
******************************************************************************* */ CREATE TABLE "Album" ("AlbumId" INTEGER NOT NULL, "Title" TEXT(160) NOT NULL, "ArtistId" INTEGER NOT NULL, CONSTRAINT "PK_Album" PRIMARY KEY ("AlbumId"));
CREATE TABLE "Artist" ("ArtistId" INTEGER NOT NULL, "Name" TEXT(120), CONSTRAINT "PK_Artist" PRIMARY KEY ("ArtistId"));
CREATE TABLE "Customer" ("CustomerId" INTEGER NOT NULL, "FirstName" TEXT(40) NOT NULL, "LastName" TEXT(20) NOT NULL, "Company" TEXT(80), "Address" TEXT(70), "City" TEXT(40), "State" TEXT(40), "Country" TEXT(40), "PostalCode" TEXT(10), "Phone" TEXT(24), "Fax" TEXT(24), "Email" TEXT(60) NOT NULL, "SupportRepId" INTEGER, CONSTRAINT "PK_Customer" PRIMARY KEY ("CustomerId"));
CREATE TABLE "Employee" ("EmployeeId" INTEGER NOT NULL, "LastName" TEXT(20) NOT NULL, "FirstName" TEXT(20) NOT NULL, "Title" TEXT(30), "ReportsTo" INTEGER, "BirthDate" DATETIME, "HireDate" DATETIME, "Address" TEXT(70), "City" TEXT(40), "State" TEXT(40), "Country" TEXT(40), "PostalCode" TEXT(10), "Phone" TEXT(24), "Fax" TEXT(24), "Email" TEXT(60), CONSTRAINT "PK_Employee" PRIMARY KEY ("EmployeeId"));
CREATE TABLE "Genre" ("GenreId" INTEGER NOT NULL, "Name" TEXT(120), CONSTRAINT "PK_Genre" PRIMARY KEY ("GenreId"));
CREATE TABLE "Invoice" ("InvoiceId" INTEGER NOT NULL, "CustomerId" INTEGER NOT NULL, "InvoiceDate" DATETIME NOT NULL, "BillingAddress" TEXT(70), "BillingCity" TEXT(40), "BillingState" TEXT(40), "BillingCountry" TEXT(40), "BillingPostalCode" TEXT(10), "Total" REAL(10, 2) NOT NULL, CONSTRAINT "PK_Invoice" PRIMARY KEY ("InvoiceId"));
CREATE TABLE "InvoiceLine" ("InvoiceLineId" INTEGER NOT NULL, "InvoiceId" INTEGER NOT NULL, "TrackId" INTEGER NOT NULL, "UnitPrice" REAL(10, 2) NOT NULL, "Quantity" INTEGER NOT NULL, CONSTRAINT "PK_InvoiceLine" PRIMARY KEY ("InvoiceLineId"));
CREATE TABLE "MediaType" ("MediaTypeId" INTEGER NOT NULL, "Name" TEXT(120), CONSTRAINT "PK_MediaType" PRIMARY KEY ("MediaTypeId"));
CREATE TABLE "Playlist" ("PlaylistId" INTEGER NOT NULL, "Name" TEXT(120), CONSTRAINT "PK_Playlist" PRIMARY KEY ("PlaylistId"));
CREATE TABLE "PlaylistTrack" ("PlaylistId" INTEGER NOT NULL, "TrackId" INTEGER NOT NULL, CONSTRAINT "PK_PlaylistTrack" PRIMARY KEY ("PlaylistId", "TrackId"));
CREATE TABLE "Track" ("TrackId" INTEGER NOT NULL, "Name" TEXT(200) NOT NULL, "AlbumId" INTEGER, "MediaTypeId" INTEGER NOT NULL, "GenreId" INTEGER, "Composer" TEXT(220), "Milliseconds" INTEGER NOT NULL, "Bytes" INTEGER, "UnitPrice" REAL(10, 2) NOT NULL, CONSTRAINT "PK_Track" PRIMARY KEY ("TrackId"));
/* ******************************************************************************
   Create Primary Key Unique Indexes
******************************************************************************* */ /* ******************************************************************************
   Create Foreign Keys
******************************************************************************* */ CREATE INDEX "IFK_AlbumArtistId" ON "Album"("ArtistId");
CREATE INDEX "IFK_CustomerSupportRepId" ON "Customer"("SupportRepId");
CREATE INDEX "IFK_EmployeeReportsTo" ON "Employee"("ReportsTo");
CREATE INDEX "IFK_InvoiceCustomerId" ON "Invoice"("CustomerId");
CREATE INDEX "IFK_InvoiceLineInvoiceId" ON "InvoiceLine"("InvoiceId");
CREATE INDEX "IFK_InvoiceLineTrackId" ON "InvoiceLine"("TrackId");
CREATE INDEX "IFK_PlaylistTrackPlaylistId" ON "PlaylistTrack"("PlaylistId");
CREATE INDEX "IFK_PlaylistTrackTrackId" ON "PlaylistTrack"("TrackId");
CREATE INDEX "IFK_TrackAlbumId" ON "Track"("AlbumId");
CREATE INDEX "IFK_TrackGenreId" ON "Track"("GenreId");
CREATE INDEX "IFK_TrackMediaTypeId" ON "Track"("MediaTypeId")
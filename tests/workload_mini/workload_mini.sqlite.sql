CREATE TABLE [Track] ([TrackId] INTEGER NOT NULL, [Name] NVARCHAR(200) NOT NULL, [Milliseconds] INTEGER NOT NULL, CONSTRAINT [PK_Track] PRIMARY KEY ([TrackId]));
INSERT INTO [Track] ([TrackId], [Name], [Milliseconds]) VALUES (1, 'Alpha', 343719), (2, 'beta', 342562), (3, 'Éclair', 230619);

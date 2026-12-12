-- Load into a disposable test database with an empty example schema.
CREATE TABLE example.workflow_publish_record (
    id INT PRIMARY KEY,
    status VARCHAR(16) NOT NULL,
    created_at DATETIME NOT NULL
);

INSERT INTO example.workflow_publish_record (id, status, created_at) VALUES
    (1, 'success', '2026-11-01 00:00:00'),
    (2, 'success', '2026-11-05 10:00:00'),
    (3, 'success', '2026-11-10 10:00:00'),
    (4, 'success', '2026-11-15 10:00:00'),
    (5, 'success', '2026-11-20 10:00:00'),
    (6, 'success', '2026-11-25 10:00:00'),
    (7, 'success', '2026-11-30 23:59:59'),
    (8, 'failed', '2026-11-01 00:00:00'),
    (9, 'failed', '2026-11-30 23:59:59'),
    (10, 'success', '2026-10-31 23:59:59'),
    (11, 'failed', '2026-10-31 23:59:59'),
    (12, 'success', '2026-12-01 00:00:00'),
    (13, 'failed', '2026-12-01 00:00:00');

"""Remove unverified recall previews from private SQLite vault copies."""

import sqlite3


def clear_chat_citation_snapshots(connection: sqlite3.Connection) -> None:
    """Retain transcripts, labels and attachments without exporting cached evidence."""
    connection.execute("PRAGMA journal_mode = DELETE")
    connection.execute("PRAGMA secure_delete = ON")
    connection.execute(
        """
        UPDATE chat_messages
        SET payload_json = json_remove(payload_json,
            '$.recalled_memories', '$.recalled_memory_summary', '$._recall_snapshot_pruned')
        WHERE json_type(payload_json, '$.recalled_memories') IS NOT NULL
           OR json_type(payload_json, '$.recalled_memory_summary') IS NOT NULL
        """
    )
    connection.execute(
        """
        UPDATE chat_outbound_deliveries
        SET content_json = json_remove(content_json,
            '$.message_payload.recalled_memories', '$.message_payload.recalled_memory_summary')
        WHERE json_type(content_json, '$.message_payload.recalled_memories') IS NOT NULL
           OR json_type(content_json, '$.message_payload.recalled_memory_summary') IS NOT NULL
        """
    )
    connection.commit()
    # Rebuild even when live cleanup has already removed the last matching row.
    connection.execute("VACUUM")

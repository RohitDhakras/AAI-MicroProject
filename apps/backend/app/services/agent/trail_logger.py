"""TrailLogger component for the Career Agent."""

import uuid
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.agent import AgentEvent

class TrailLogger:
    """Logs agent events and execution trail to the database."""

    @staticmethod
    async def log(
        db: AsyncSession,
        run_id: uuid.UUID,
        event_type: str,
        agent_name: str,
        source: str,
        summary: str,
        payload: dict[str, Any]
    ) -> None:
        """Writes an agent event to the database trail."""
        event = AgentEvent(
            run_id=run_id,
            event_type=event_type,
            agent_name=agent_name,
            source=source,
            summary=summary,
            payload=payload
        )
        db.add(event)
        await db.commit()

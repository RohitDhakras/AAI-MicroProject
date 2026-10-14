import asyncio
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import select
from app.models.agent import AgentRun, AgentEvent
from tests.backend.test_agent import test_transient_failure_then_success, test_unsupported_claim_fault_rejected_by_truth_guard, test_weak_base_version_triggers_switch

async def main():
    from app.core.database import Base
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        
    async_session = sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with async_session() as session:
        try:
            await test_transient_failure_then_success(session)
            print("test_transient_failure_then_success PASS")
        except Exception as e:
            print("test_transient_failure_then_success FAIL:", e)
            
        # print trail
        res = await session.execute(select(AgentEvent).order_by(AgentEvent.created_at))
        events = res.scalars().all()
        for e in events:
            print(f"{e.agent_name} -> {e.event_type}: {e.summary}")

if __name__ == "__main__":
    asyncio.run(main())

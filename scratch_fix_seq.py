import re

def fix():
    with open('apps/backend/app/models/agent.py', 'r') as f:
        c = f.read()
    c = re.sub(r'\s*seq: Mapped\[int\].*?unique=True,\n    \)', '', c, flags=re.DOTALL)
    c = c.replace('order_by="AgentEvent.seq"', 'order_by="AgentEvent.created_at"')
    with open('apps/backend/app/models/agent.py', 'w') as f:
        f.write(c)

    with open('apps/backend/alembic/versions/006_agent_models.py', 'r') as f:
        c = f.read()
    c = re.sub(r'\s*sa\.Column\(\'seq\', sa\.Integer\(\), autoincrement=True, nullable=False\),', '', c)
    c = re.sub(r',\s*sa\.UniqueConstraint\(\'seq\'\)', '', c)
    with open('apps/backend/alembic/versions/006_agent_models.py', 'w') as f:
        f.write(c)

    with open('apps/backend/app/api/v1/endpoints/agent.py', 'r') as f:
        c = f.read()
    c = re.sub(r'\s*\"seq\": e\.seq,', '', c)
    with open('apps/backend/app/api/v1/endpoints/agent.py', 'w') as f:
        f.write(c)

fix()


"""gRPC plumbing shared by the coordinator (client) and the workers (server).

Real gRPC over HTTP/2 with JSON-encoded messages, so no protoc code generation
is needed.  The service contract is described in ``worker.proto``.

    service Worker {
      rpc RunAgent (RunRequest) returns (RunReply);   // start (or resume) one agent run
      rpc GetLoad  (Empty)      returns (LoadReply);  // current load, used for heartbeats
      rpc Crash    (Empty)      returns (Empty);      // demo only: simulate a worker crash
    }
"""

from __future__ import annotations

import json
from typing import Any

SERVICE = "resumeforge.Worker"
METHODS = ("RunAgent", "GetLoad", "Crash")


def encode(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj).encode()


def decode(data: bytes) -> dict[str, Any]:
    return json.loads(data.decode() or "{}")

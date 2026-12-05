"""
Live Verification Script for Evie Voice Dispatch & FastAPI Endpoint.

Imports the actual FastAPI app from main.py, starts the VoiceAutomationService in a background thread,
patches identity() for dev environment verification, and uses FastAPI TestClient to simulate sequential commands:
1. "new tab"
2. "click completely_nonexistent_widget_12345"

Outputs raw JSON from the live API handler.
"""

import json
import sys
import threading
import time
from unittest.mock import patch

from fastapi.testclient import TestClient

# Import actual FastAPI app from main.py
from main import app
from services.computer_control.voice_automation_service import VoiceAutomationService, get_default_socket_path
from services.computer_control_router import ComputerControlRuntime

def main():
    sock_path = get_default_socket_path()
    service = VoiceAutomationService(socket_path=sock_path)
    stop_event = threading.Event()
    
    # Run the real IPC VoiceAutomationService in a background thread
    server_thread = threading.Thread(target=service.run_server, args=(stop_event,), daemon=True)
    server_thread.start()
    time.sleep(0.3)

    client = TestClient(app)
    session_id = f"verify_sess_{int(time.time())}"

    # Bypass binary signature check for local dev verification script
    with patch.object(ComputerControlRuntime, "identity", return_value=(True, [])):
        print("=== STARTING VOICE AUTOMATION SESSION ===", flush=True)
        start_resp = client.post("/voice/automation", json={"action": "start", "session_id": session_id})
        print(f"Start Response ({start_resp.status_code}): {json.dumps(start_resp.json(), indent=2)}", flush=True)

        print("\n=== COMMAND 1: 'new tab' ===", flush=True)
        cmd1_resp = client.post("/voice/automation", json={"action": "command", "session_id": session_id, "transcript": "new tab"})
        print(f"RAW JSON 1: {json.dumps(cmd1_resp.json(), indent=2)}", flush=True)

        print("\n=== COMMAND 2: 'click completely_nonexistent_widget_12345' ===", flush=True)
        cmd2_resp = client.post("/voice/automation", json={"action": "command", "session_id": session_id, "transcript": "click completely_nonexistent_widget_12345"})
        print(f"RAW JSON 2: {json.dumps(cmd2_resp.json(), indent=2)}", flush=True)

        print("\n=== STOPPING VOICE AUTOMATION SESSION ===", flush=True)
        stop_resp = client.post("/voice/automation", json={"action": "stop", "session_id": session_id})
        print(f"Stop Response ({stop_resp.status_code}): {json.dumps(stop_resp.json(), indent=2)}", flush=True)

    stop_event.set()

if __name__ == "__main__":
    main()

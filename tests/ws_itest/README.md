# Live websocket integration tests for the assistant (no browser needed)
Drives the running Reflex backend exactly like the browser (socket.io `/_event?token=`, boot event in `auth`).
1. Start the backend detached: `setsid nohup reflex run --env dev --backend-only > /tmp/reflex.log 2>&1 &`
2. Create demo users doctor/nurse/receptionist/biller (password `pass12345`, same `clinic_id` as admin) for `run2.py`.
3. From the project root: `PYTHONPATH=tests/ws_itest:. python3 tests/ws_itest/run1.py` (chat basics), `run2.py` (RBAC matrix + forged clicks),
   `run3.py` (buttons, PDFs, memory, Clear, logout), `run4.py` (deep links -> page state; registry routes are real pages).
State vars arrive in deltas with an `_rx_state_` suffix. Needs `pip install "python-socketio[client]" websocket-client`.

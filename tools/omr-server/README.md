# Local OMR Server

## Setup
```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python main.py
```

The first start downloads homr's CPU models (about 175 MB) into the venv
before the worker pool starts. An existing venv picks up a homr upgrade with
the same `pip install -r requirements.txt`; restart the server afterwards.

## Expose via ngrok
```bash
ngrok http 8000
```

import wave
import math
import struct
import asyncio
import traceback
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import ai_pipeline
import alerts
from ai_pipeline import transcribe_audio, generate_reply, text_to_pcm
from alerts import supabase, log_chat, handle_actions

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

WAKE_WORDS = ("jinni", "jinny", "jinie", "jinei", "jini", "jinnee", "jenie", "jenny", "jennie", "jeni", "genie", "gennie", "geny", "geni", "jeannie", "jeanie", "jeany", "jeani", "gini", "ginny", "ginnie", "ginie", "zini", "zinny", "जिनी", "जीनी", "जिन्नी", "जेनी")
STOP_WORDS = ("stop", "bye", "goodbye", "good night", "that's all", "thats all", "thank you", "thanks", "sleep", "थांबा", "बाय", "रुक जाओ", "बस")
awake_mode = False
active_esp32_ws: WebSocket | None = None

def push_led_to_esp32(state: bool):
    if active_esp32_ws is not None:
        asyncio.create_task(active_esp32_ws.send_json({"cmd": "set_led", "state": state}))

alerts.led_push_callback = push_led_to_esp32

class ChatRequest(BaseModel):
    message: str

class VolumeRequest(BaseModel):
    volume: int

class WifiConfigRequest(BaseModel):
    ssid: str
    password: str

@app.get("/")
def health_check():
    return {"status": "Jinie Care Render Backend Active"}

@app.get("/api/history")
def get_history():
    chats = []
    if supabase:
        try:
            res = supabase.table("chat_logs").select("*").order("created_at", desc=True).limit(40).execute()
            if res.data:
                chats = list(reversed(res.data))
        except Exception:
            pass
    return {"chats": chats, "server_ip": "Render Cloud"}

@app.delete("/api/history")
def clear_history():
    if supabase:
        try:
            supabase.table("chat_logs").delete().neq("id", "00000000-0000-0000-0000-000000000000").execute()
        except Exception:
            pass
    return {"cleared": True}

@app.post("/api/volume")
async def set_volume(req: VolumeRequest):
    ai_pipeline.current_volume = max(0.05, min(1.0, req.volume / 100.0))
    return {"volume": req.volume}

@app.post("/api/wifi")
async def update_esp32_wifi(req: WifiConfigRequest):
    if active_esp32_ws is None:
        return {"ok": False, "error": "ESP32 not connected yet."}
    await active_esp32_ws.send_json({"cmd": "set_wifi", "ssid": req.ssid, "password": req.password})
    return {"ok": True, "message": f"Sent Wi-Fi '{req.ssid}' to ESP32. Device rebooting..."}

@app.post("/api/chat")
async def test_chat(req: ChatRequest):
    log_chat("dashboard", "user", req.message)
    reply, actions = generate_reply(req.message)
    handle_actions(actions)
    log_chat("dashboard", "assistant", reply)
    return {"user": req.message, "reply": reply, "actions": actions}

@app.websocket("/ws/audio")
async def audio_websocket(websocket: WebSocket):
    global awake_mode, active_esp32_ws
    await websocket.accept()
    active_esp32_ws = websocket
    print(">>> ESP32 WebSocket Connected!")
    audio_buffer = bytearray()
    try:
        while True:
            data = await websocket.receive()
            if data["type"] == "websocket.disconnect":
                break
            if "bytes" in data and data["bytes"]:
                audio_buffer.extend(data["bytes"])
            elif "text" in data and data["text"] == "END":
                if len(audio_buffer) < 8000:
                    audio_buffer.clear()
                    await websocket.send_json({"user": "", "reply": "", "actions": [], "awake": awake_mode})
                    continue

                samples = struct.unpack(f"<{len(audio_buffer)//2}h", audio_buffer)
                rms = int(math.sqrt(sum(s * s for s in samples) / max(1, len(samples))))
                if rms < 220:
                    audio_buffer.clear()
                    await websocket.send_json({"user": "", "reply": "", "actions": [], "awake": awake_mode})
                    continue

                with wave.open("input.wav", "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(audio_buffer)
                audio_buffer.clear()

                user_text = transcribe_audio("input.wav")
                clean_lower = user_text.lower().strip(" .,!?")
                print(f">>> Heard (awake={awake_mode}): {user_text}")

                if not awake_mode:
                    if any(w in clean_lower for w in WAKE_WORDS):
                        awake_mode = True
                    else:
                        await websocket.send_json({"user": "", "reply": "", "actions": [], "awake": False})
                        continue

                log_chat("esp32", "user", user_text)
                reply_text, actions = generate_reply(user_text)
                if any(a.get("name") == "stop_conversation" for a in actions) or any(w in clean_lower for w in STOP_WORDS):
                    awake_mode = False

                handle_actions(actions)
                log_chat("esp32", "assistant", reply_text)

                pcm_path = await text_to_pcm(reply_text)
                with open(pcm_path, "rb") as f:
                    pcm_bytes = f.read()
                for i in range(0, len(pcm_bytes), 1024):
                    await websocket.send_bytes(pcm_bytes[i:i+1024])
                await websocket.send_json({"user": user_text, "reply": reply_text, "actions": actions, "awake": awake_mode})
    except WebSocketDisconnect:
        print(">>> ESP32 disconnected")
    except Exception as e:
        print(">>> ERROR in WebSocket:", e)
        traceback.print_exc()
    finally:
        if active_esp32_ws is websocket:
            active_esp32_ws = None

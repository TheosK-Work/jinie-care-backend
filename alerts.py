import os
import urllib.request
import urllib.parse
from supabase import create_client
from dotenv import load_dotenv

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

supabase = create_client(SUPABASE_URL, SUPABASE_KEY) if SUPABASE_URL and "your_" not in SUPABASE_URL else None
led_push_callback = None

def send_telegram_alert(message: str):
    if not BOT_TOKEN or not CHAT_ID or "your_" in BOT_TOKEN:
        return False
    try:
        base = "https://" + "api." + "telegram.org/bot" + BOT_TOKEN + "/sendMessage"
        params = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": message})
        with urllib.request.urlopen(f"{base}?{params}") as res:
            return True
    except Exception as e:
        print("Telegram warning:", e)
        return False

def log_chat(source: str, role: str, content: str, sentiment: str = "calm"):
    if supabase:
        try:
            supabase.table("chat_logs").insert({
                "source": source,
                "role": role,
                "content": content,
                "sentiment": sentiment
            }).execute()
        except Exception as e:
            print("Supabase log_chat warning:", e)

def handle_actions(actions: list):
    for action in actions:
        name = action.get("name")
        args = action.get("args", {})

        if name == "toggle_led":
            state = bool(args.get("state", False))
            if led_push_callback:
                led_push_callback(state)
            if supabase:
                try:
                    supabase.table("device_state").upsert({"id": 1, "led_on": state}).execute()
                except Exception as e:
                    print("Supabase device_state warning:", e)

        elif name == "trigger_alert":
            reason = args.get("reason", "Emergency alert triggered")
            severity = args.get("severity", "critical")
            send_telegram_alert(f"🚨 JINIE CARE ALERT ({severity.upper()}): {reason}")
            if supabase:
                try:
                    supabase.table("alerts").insert({
                        "type": "emergency_voice",
                        "severity": severity,
                        "message": reason
                    }).execute()
                except Exception as e:
                    print("Supabase alerts warning:", e)

        elif name == "log_medication":
            med_name = args.get("med_name", "Daily Medication")
            if supabase:
                try:
                    supabase.table("meds_log").insert({"med_name": med_name}).execute()
                except Exception as e:
                    print("Supabase meds_log warning:", e)

import os
import subprocess
import edge_tts
from groq import Groq
from google import genai
from google.genai import types
from supabase import create_client
from dotenv import load_dotenv

load_dotenv()

groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))
gemini_client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
supabase = create_client(SUPABASE_URL, SUPABASE_KEY) if SUPABASE_URL and "your_" not in SUPABASE_URL else None

local_history = []
current_volume = 0.65

SYSTEM_PROMPT = '''
You are Jinie, a deeply caring, warm, and respectful elderly care companion—like a loving family member.
Remember everything the user tells you in the conversation history (such as their name, preferences, family, or how they feel) and address them warmly by name once they share it.
Speak naturally, politely, and respectfully in 1 short sentence in the exact language the user speaks (English, Hindi, or Marathi). NEVER use words like "dear", "sweetheart", "darling", or "honey". Address the user only by their name if known, or speak directly without pet names.
Never sound blunt, rushed, or robotic.
Call the matching tool immediately when needed:
- toggle_led: Turn light/LED on or off.
- trigger_alert: User reports dizziness, pain, falling, emergency, or asks for help.
- log_medication: User confirms they took their medicine.
- stop_conversation: User says stop, bye, goodbye, thank you, thanks, that is all, good night, or concludes the conversation.
'''

def toggle_led(state: bool) -> str:
    """Turn the room light or LED on (True) or off (False)."""
    return f"LED set to {'ON' if state else 'OFF'}"

def trigger_alert(reason: str, severity: str = "critical") -> str:
    """Trigger an emergency caregiver alert when the user is in distress or needs help."""
    return f"ALERT TRIGGERED: {reason}"

def log_medication(med_name: str) -> str:
    """Log that the elderly user has taken a specific medication."""
    return f"Logged medication: {med_name}"

def stop_conversation() -> str:
    """Stop continuous listening mode when the user says goodbye or stop listening."""
    return "STOP_CONVERSATION"

def transcribe_audio(wav_path: str) -> str:
    with open(wav_path, "rb") as audio_file:
        wav_bytes = audio_file.read()
    for whisper_model in ("whisper-large-v3", "whisper-large-v3-turbo"):
        try:
            transcription = groq_client.audio.transcriptions.create(
                file=(wav_path, wav_bytes),
                model=whisper_model,
                response_format="text"
            )
            return transcription.strip()
        except Exception as e:
            print(f">>> Groq {whisper_model} skipped ({e}), trying fallback...")
    resp = gemini_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=[
            "Transcribe this spoken audio accurately in English, Hindi, or Marathi. Return ONLY the exact spoken words, nothing else.",
            types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav")
        ]
    )
    return (resp.text or "").strip()

def get_recent_contents(current_user_text: str):
    history_rows = []
    if supabase:
        try:
            res = supabase.table("chat_logs").select("role,content").order("created_at", desc=True).limit(12).execute()
            if res.data:
                history_rows = list(reversed(res.data))
        except Exception:
            history_rows = local_history[-12:]
    else:
        history_rows = local_history[-12:]

    contents = []
    for row in history_rows:
        role = "model" if row["role"] == "assistant" else "user"
        contents.append(types.Content(role=role, parts=[types.Part.from_text(text=row["content"])]))

    if not contents or contents[-1].parts[0].text != current_user_text:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=current_user_text)]))
    return contents

def generate_reply(user_text: str):
    actions = []
    contents = get_recent_contents(user_text)

    response = gemini_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[toggle_led, trigger_alert, log_medication, stop_conversation],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.6,
        ),
    )

    fallback_reply = "I'm right here with you. How can I help you feel comfortable?"

    if response.function_calls:
        for call in response.function_calls:
            actions.append({"name": call.name, "args": call.args})
            if call.name == "toggle_led":
                st = call.args.get("state", True)
                fallback_reply = "Of course, I've turned the light on so you can see clearly." if st else "Alright, I've turned the light off so you can rest comfortably."
            elif call.name == "trigger_alert":
                fallback_reply = "Please sit down and stay calm. I've notified your caregiver right away so help is on the way."
            elif call.name == "log_medication":
                med = call.args.get("med_name", "your medicine")
                fallback_reply = f"That's wonderful, I've noted that you took {med}. Take good care of yourself."
            elif call.name == "stop_conversation":
                fallback_reply = "Alright, I'll rest quietly now. Just press the button whenever you need me!"

    reply_text = response.text.strip() if response.text else fallback_reply
    local_history.append({"role": "user", "content": user_text})
    local_history.append({"role": "assistant", "content": reply_text})
    return reply_text, actions

async def text_to_pcm(text: str, out_pcm_path: str = "reply.pcm"):
    mp3_path = "temp_reply.mp3"
    if os.path.exists(mp3_path):
        os.remove(mp3_path)
    voice = "en-IN-PrabhatNeural"
    if any("\u0900" <= ch <= "\u097F" for ch in text):
        marathi_markers = ("आहे", "करा", "नाही", "मला", "तुम्ही", "काळजी", "नक्कीच")
        voice = "mr-IN-ManoharNeural" if any(w in text for w in marathi_markers) else "hi-IN-MadhurNeural"

    try:
        communicate = edge_tts.Communicate(text, voice, rate="+0%")
        await communicate.save(mp3_path)
    except Exception:
        communicate = edge_tts.Communicate(text, "en-IN-NeerjaNeural")
        await communicate.save(mp3_path)

    subprocess.run(
        ["ffmpeg", "-y", "-i", mp3_path, "-filter:a", f"volume={current_volume}", "-ar", "16000", "-ac", "1", "-f", "s16le", out_pcm_path],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    return out_pcm_path

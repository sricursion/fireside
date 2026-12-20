"""Fireside: a festive family translator.

One Lambda behind a Function URL:
  GET  /                 the web app
  POST /api/turn         one spoken turn -> transcript, translation, spoken translation
  GET  /api/session      every turn of a gathering (the keepsake)
"""
import base64
import json
import os
import re
import time
import urllib.request
import uuid
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config

BUCKET = os.environ["BUCKET"]
TABLE = os.environ["TABLE"]
OPENAI_PARAM = os.environ.get("OPENAI_PARAM", "")
BUDGET_USD = float(os.environ.get("BUDGET_USD", "12"))
VOCAB_TA = os.environ.get("VOCAB_TA", "")  # Transcribe custom vocabulary: Pongal, kolam, ...

REGION = os.environ.get("AWS_REGION", "ap-south-1")
# Regional endpoint + SigV4: presigned links from the global endpoint fail for ap-south-1 buckets.
s3 = boto3.client("s3", region_name=REGION, endpoint_url=f"https://s3.{REGION}.amazonaws.com",
                  config=Config(signature_version="s3v4"))
transcribe = boto3.client("transcribe")
translate = boto3.client("translate")
polly = boto3.client("polly")
ssm = boto3.client("ssm")
bedrock = boto3.client("bedrock-runtime", config=Config(read_timeout=8, connect_timeout=3, retries={"max_attempts": 1}))
BEDROCK_MODEL = os.environ.get("BEDROCK_MODEL", "apac.amazon.nova-lite-v1:0")
table = boto3.resource("dynamodb").Table(TABLE)

# code -> (Transcribe language code, how we speak it)
# Polly has Indian voices only for Hindi and Indian English.
# Every language is spoken by the natural voice; Polly is the fallback for English and Hindi.
LANGS = {
    "en": ("en-IN", "polly"),
    "hi": ("hi-IN", "polly"),
    "ta": ("ta-IN", "openai"),
    "kn": ("kn-IN", "openai"),
    "mr": ("mr-IN", "openai"),
    "bn": ("bn-IN", "openai"),
    "te": ("te-IN", "openai"),
    "pa": ("pa-IN", "openai"),
    "gu": ("gu-IN", "openai"),
    "ml": ("ml-IN", "openai"),
}

_openai_key = None
HERE = os.path.dirname(__file__)


def handler(event, _context):
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/")
    try:
        if method == "GET" and path == "/":
            with open(os.path.join(HERE, "index.html"), encoding="utf-8") as f:
                return {"statusCode": 200, "headers": {"content-type": "text/html; charset=utf-8"}, "body": f.read()}
        if method == "POST" and path == "/api/turn":
            return _json(200, turn(_body(event)))
        if method == "POST" and path == "/api/say":
            return _json(200, say(_body(event)))
        if method == "POST" and path == "/api/question":
            return _json(200, add_question(_body(event)))
        if method == "GET" and path == "/api/session":
            sid = (event.get("queryStringParameters") or {}).get("sid", "")
            turns, cards = session(sid)
            return _json(200, {"turns": turns, "cards": cards})
        return _json(404, {"error": "not found"})
    except ValueError as e:
        return _json(400, {"error": str(e)})
    except Exception as e:  # surface the reason in the UI instead of a blank 502
        print("ERROR", repr(e))
        return _json(500, {"error": str(e)[:300]})


def turn(req):
    sid = _clean(req.get("sid"))
    src, dst = req.get("src"), req.get("dst")
    speaker = req.get("speaker", "")[:40]
    if src not in LANGS or dst not in LANGS or src == dst:
        raise ValueError("pick two different supported languages")
    # The browser sends raw 16 kHz mono 16-bit PCM, which Transcribe streaming takes directly.
    pcm = base64.b64decode(req.get("audio", ""))
    if not 8000 < len(pcm) < 4_000_000:
        raise ValueError("recording is too short or longer than two minutes")
    # Transcribe streaming: $0.024 a minute, billed with a 15-second minimum.
    charge(max(len(pcm) / 32000, 15) / 60 * 0.024)

    tid = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
    src_key = f"sessions/{sid}/{tid}-said.wav"
    s3.put_object(Bucket=BUCKET, Key=src_key, Body=_wav(pcm), ContentType="audio/wav")

    t0 = time.time()
    try:
        heard, stt = stream_to_text(pcm, LANGS[src][0]), "streaming"
    except Exception as e:  # streaming not available: fall back to a batch job
        print("streaming failed, using batch:", repr(e))
        heard, stt = speech_to_text(src_key, LANGS[src][0], "wav", tid), "batch"
    print(f"stt={stt} lang={src} secs={time.time() - t0:.1f}")
    if not heard:
        raise ValueError("couldn't hear anything, try again a little closer")
    return _finish(sid, tid, speaker, src, dst, heard, src_key, req.get("kind", "talk"))


def say(req):
    """A tapped question card: translate it and speak it to the elder, no microphone."""
    sid = _clean(req.get("sid"))
    src, dst = req.get("src"), req.get("dst")
    text = (req.get("text") or "").strip()[:300]
    if src not in LANGS or dst not in LANGS or src == dst or not text:
        raise ValueError("bad question card")
    tid = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
    return _finish(sid, tid, req.get("speaker", "")[:40], src, dst, text, "", "question")


def charge(usd):
    """App-level cost meter. Refuses work once the estimated AWS spend reaches BUDGET_USD.

    One atomic counter in DynamoDB, so it holds across concurrent Lambdas.
    """
    try:
        table.update_item(
            Key={"sid": "_meter", "tid": "total"},
            UpdateExpression="ADD usd :x",
            ConditionExpression="attribute_not_exists(usd) OR usd < :cap",
            ExpressionAttributeValues={":x": Decimal(str(round(usd, 6))), ":cap": Decimal(str(BUDGET_USD))},
        )
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        raise ValueError("this demo has used its translation budget for the week")


def _finish(sid, tid, speaker, src, dst, heard, src_key, kind):
    # Translate $15 per million characters; Polly neural $16 per million (translation runs about 2x longer).
    charge(len(heard) * 15e-6 + len(heard) * 2 * 16e-6)
    said = translate_text(heard, src, dst)

    out_key, voice = None, ("natural" if dst in NATURAL_TTS and openai_key() else "polly" if dst in ("en", "hi") else None)
    mp3 = text_to_speech(said, dst, slow=speaker.startswith("young:"))  # slower when the elder listens
    if mp3:
        out_key = f"sessions/{sid}/{tid}-translated.mp3"
        s3.put_object(Bucket=BUCKET, Key=out_key, Body=mp3, ContentType="audio/mpeg")
    else:
        voice = None

    title = story_title(said, dst) if speaker.startswith("elder:") and kind == "talk" else ""

    item = {
        "sid": sid, "tid": tid, "speaker": speaker, "src": src, "dst": dst,
        "heard": heard, "said": said, "src_key": src_key, "out_key": out_key or "",
        "voice": voice or "", "kind": kind, "title": title, "at": Decimal(int(time.time())),
    }
    table.put_item(Item=item)
    return _public(item)


LANG_NAMES = {"en": "English", "hi": "Hindi", "ta": "Tamil", "kn": "Kannada", "mr": "Marathi", "bn": "Bengali",
              "te": "Telugu", "pa": "Punjabi", "gu": "Gujarati", "ml": "Malayalam"}
LLM_MODELS = [m for m in os.environ.get("LLM_MODELS", "gpt-5.4-mini,gpt-4.1-mini").split(",") if m]


def translate_text(text, src, dst):
    """Elder's speech -> English/Hindi.

    For Tamil and the other regional languages, Amazon Translate mistranslated everyday festival and
    kitchen words ("moong dal" -> "moss", "draw a kolam" -> "put a ball"), so those go through a
    language model with a glossary: Amazon Bedrock first, OpenAI if Bedrock isn't enabled, and
    Amazon Translate (with our custom terminology) as the final fallback, so a turn never fails.
    """
    if src == "en" or src == "hi" and dst == "en":
        who = "a grandchild speaking to a grandparent" if src == "en" else "a family member at a festive gathering"
        prompt = (f"Translate this {LANG_NAMES[src]} speech from {who} into natural, warm, respectful spoken "
                  f"{LANG_NAMES[dst]}, the way a family really talks. Keep the meaning exact. Reply with only the translation.")
    else:
        prompt = (f"Translate this {LANG_NAMES[src]} speech, transcribed from a grandparent at a family gathering, into "
                  f"natural spoken {LANG_NAMES[dst]}. Keep it faithful and warm, keep her tense (she is often telling a "
                  "memory), and keep Indian festival, food and family words the way Indian families say them in English, for "
                  "example: Diwali, diya, rangoli, Lohri, rewri, gajak, Makar Sankranti, til ladoo, Uttarayan, Pongal, kolam, "
                  "sakkarai pongal, Bihu, pitha, Christmas, plum cake, Eid, sevaiyan, moong dal, jaggery, ghee, halwa, "
                  "Nani, Dadi, Paati, Thatha, Amma, Baba. "
                  "Reply with only the translation.")
    out = llm(prompt, text, max_tokens=400)
    if out and dst == "en":
        out = re.sub(r"[\u0900-\u0DFF]+", "", out)  # guard: no stray Indic letters left inside English words
    if out:
        return out
    names = [n for n in (terminology(src),) if n]  # only from the elder's language: the other way it overrode words
    return translate.translate_text(Text=text, SourceLanguageCode=src, TargetLanguageCode=dst,
                                    **({"TerminologyNames": names} if names else {}))["TranslatedText"]


def llm(system, text, max_tokens=60):
    """Amazon Bedrock (Nova Lite) first; OpenAI gpt-4o-mini if Bedrock isn't enabled on the account."""
    global _bedrock_blocked
    try:
        if _bedrock_blocked:
            raise RuntimeError("Bedrock not enabled on this account (cached)")
        r = bedrock.converse(modelId=BEDROCK_MODEL, system=[{"text": system}],
                             messages=[{"role": "user", "content": [{"text": text[:3000]}]}],
                             inferenceConfig={"maxTokens": max_tokens, "temperature": 0.3})
        print("llm via bedrock")
        return r["output"]["message"]["content"][0]["text"].strip()
    except Exception as e:
        if "not allowed" in str(e) or "AccessDenied" in type(e).__name__:
            _bedrock_blocked = True  # don't pay a wasted round trip on every turn
        print("bedrock unavailable:", type(e).__name__, str(e)[:100])
    key = openai_key()
    if not key:
        return ""
    for model in LLM_MODELS:  # strongest fast model first, then a fallback
        body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": text[:3000]}]}
        if model.startswith("gpt-5"):
            body.update(max_completion_tokens=max_tokens, reasoning_effort="none")
        else:
            body.update(max_tokens=max_tokens, temperature=0.3)
        try:
            req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=json.dumps(body).encode(), method="POST",
                                         headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=12) as r:
                out = json.loads(r.read())["choices"][0]["message"]["content"].strip()
            if out:
                print("llm via", model)
                return out
        except Exception as e:
            print(f"{model} unavailable:", type(e).__name__)
    return ""


TITLE_PROMPT = ("You title chapters of a family storybook. Reply with only a warm title of 3 to 6 words "
                "in {lang}, no quotes, no trailing full stop.")


def story_title(text, lang="en"):
    """A short storybook heading for one of the elder's answers.

    Tries Amazon Bedrock (Nova Lite) first; if Bedrock isn't enabled on the account,
    falls back to OpenAI. If neither works the chapter simply has no heading.
    """
    if len(text) < 40:
        return ""
    try:
        charge(0.0005)
    except ValueError:
        return ""  # over budget: skip the title, keep the story
    out = llm(TITLE_PROMPT.format(lang=LANG_NAMES.get(lang, "English")), text[:1500], max_tokens=24)
    return out.strip().strip('"').rstrip(".")[:80]


# Festival words Amazon Translate gets wrong without help ("kolam" came back as "ball").
TERMS = {
    "ta": [("கோலம்", "kolam"), ("கோலங்கள்", "kolams"), ("சர்க்கரை பொங்கல்", "sakkarai pongal"),
           ("சர்க்கரைப் பொங்கல்", "sakkarai pongal"), ("பாசிப் பருப்பு", "moong dal"), ("பாசி பருப்பு", "moong dal"),
           ("பாசிப் பருப்பையும்", "moong dal"), ("பாசி பருப்பையும்", "moong dal"), ("வெல்லம்", "jaggery"),
           ("பாட்டி", "Paati"), ("தாத்தா", "Thatha"), ("முறுக்கு", "murukku"), ("பாயசம்", "payasam")],
    "hi": [("रंगोली", "rangoli"), ("लड्डू", "laddoos"), ("दिये", "diyas"), ("दीये", "diyas"), ("नानी", "Nani"),
           ("दादी", "Dadi"), ("लोहड़ी", "Lohri"), ("गुझिया", "gujiya")],
}
_terms_ready = {}
_bedrock_blocked = False


def terminology(lang):
    """Name of our custom terminology for this Indian language, imported once per container."""
    if lang not in TERMS:
        return None
    if lang not in _terms_ready:
        name = f"fireside-{lang}"
        try:
            csv = f"{lang},en\n" + "\n".join(f"{a},{b}" for a, b in TERMS[lang])
            translate.import_terminology(Name=name, MergeStrategy="OVERWRITE",
                                         TerminologyData={"File": csv.encode("utf-8"), "Format": "CSV",
                                                          "Directionality": "MULTI"})
            _terms_ready[lang] = name
        except Exception as e:
            print("no terminology:", type(e).__name__, str(e)[:120])
            _terms_ready[lang] = None
    return _terms_ready[lang]


def stream_to_text(pcm, lang_code):
    """Amazon Transcribe streaming: text back in about the length of the clip."""
    import asyncio
    from amazon_transcribe.client import TranscribeStreamingClient

    async def run():
        client = TranscribeStreamingClient(region=os.environ.get("AWS_REGION", "ap-south-1"))
        extra = {"vocabulary_name": VOCAB_TA} if lang_code == "ta-IN" and VOCAB_TA else {}
        stream = await client.start_stream_transcription(
            language_code=lang_code, media_sample_rate_hz=16000, media_encoding="pcm", **extra)
        finals = []

        async def write():
            chunk = 3200  # 100 ms of audio
            for i in range(0, len(pcm), chunk):
                await stream.input_stream.send_audio_event(audio_chunk=pcm[i:i + chunk])
                await asyncio.sleep(0.02)  # faster than real time, but not a flood
            await stream.input_stream.end_stream()

        async def read():
            async for event in stream.output_stream:
                for r in event.transcript.results:
                    if not r.is_partial and r.alternatives:
                        finals.append(r.alternatives[0].transcript)

        await asyncio.wait_for(asyncio.gather(write(), read()), timeout=60)
        return " ".join(finals).strip()

    return asyncio.run(run())


def _wav(pcm, rate=16000):
    import struct
    return (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " +
            struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) +
            b"data" + struct.pack("<I", len(pcm)) + pcm)


def speech_to_text(key, lang_code, fmt, tid):
    job = f"fireside-{tid}"
    transcribe.start_transcription_job(
        TranscriptionJobName=job,
        LanguageCode=lang_code,
        MediaFormat=fmt,
        Media={"MediaFileUri": f"s3://{BUCKET}/{key}"},
        OutputBucketName=BUCKET,
        **({"Settings": {"VocabularyName": VOCAB_TA}} if lang_code == "ta-IN" and VOCAB_TA else {}),
        OutputKey=f"transcripts/{job}.json",
    )
    deadline = time.time() + 50
    while time.time() < deadline:
        status = transcribe.get_transcription_job(TranscriptionJobName=job)["TranscriptionJob"]
        state = status["TranscriptionJobStatus"]
        if state == "COMPLETED":
            doc = json.loads(s3.get_object(Bucket=BUCKET, Key=f"transcripts/{job}.json")["Body"].read())
            return doc["results"]["transcripts"][0]["transcript"].strip()
        if state == "FAILED":
            raise RuntimeError("transcription failed: " + status.get("FailureReason", "unknown"))
        time.sleep(1)
    raise RuntimeError("transcription took too long")


NATURAL_TTS = set(LANGS)  # the natural voice speaks all ten languages
TTS_VOICE_EN = os.environ.get("TTS_VOICE_EN", "cedar")      # English
TTS_VOICE_INDIC = os.environ.get("TTS_VOICE_INDIC", "marin")  # all Indian languages


def text_to_speech(text, lang, slow=False):
    """Speak the translation in a natural human-sounding voice (OpenAI gpt-4o-mini-tts).

    Amazon Polly's Kajal sounded robotic next to it, so Polly is now the fallback for English and Hindi.
    """
    if lang in NATURAL_TTS:
        audio = natural_voice(text, lang, slow)
        if audio:
            return audio
    if lang in ("en", "hi"):
        safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        ssml = f'<speak><prosody rate="{"88%" if slow else "100%"}">{safe}</prosody></speak>'
        r = polly.synthesize_speech(
            Text=ssml, TextType="ssml", VoiceId="Kajal", Engine="neural", OutputFormat="mp3",
            LanguageCode="hi-IN" if lang == "hi" else "en-IN",
        )
        return r["AudioStream"].read()
    return None


def natural_voice(text, lang, slow):
    key = openai_key()
    if not key:
        return None
    name = LANG_NAMES[lang]
    if slow:  # the grandparent is listening
        instructions = (f"Speak {name} to an elderly grandparent at a family festival: warm, gentle, affectionate, clear and "
                        "unhurried, with natural pauses, like a loving grandchild. Never robotic.")
    else:
        instructions = (f"Natural, warm, conversational {name} with a light Indian accent, like a grandchild happily retelling "
                        "what grandma just said at a family festival. Expressive and human, never like an announcer.")
    body = json.dumps({"model": "gpt-4o-mini-tts", "voice": TTS_VOICE_EN if lang == "en" else TTS_VOICE_INDIC, "input": text, "instructions": instructions}).encode()
    try:
        req = urllib.request.Request("https://api.openai.com/v1/audio/speech", data=body, method="POST",
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.read()
    except Exception as e:
        print("natural voice unavailable:", type(e).__name__)
        return None


def openai_key():
    global _openai_key
    if _openai_key is None:
        _openai_key = ""
        if OPENAI_PARAM:
            try:
                _openai_key = ssm.get_parameter(Name=OPENAI_PARAM, WithDecryption=True)["Parameter"]["Value"]
            except Exception as e:
                print("no OpenAI key:", type(e).__name__)
    return _openai_key


def add_question(req):
    """A relative (maybe abroad) adds a question for the elder before the gathering."""
    sid = _clean(req.get("sid"))
    text = " ".join((req.get("text") or "").split())[:200]
    who = " ".join((req.get("from") or "").split())[:40]
    if len(text) < 5:
        raise ValueError("write a question of at least a few words")
    existing = table.query(KeyConditionExpression=Key("sid").eq(sid) & Key("tid").begins_with("card#"),
                           Select="COUNT")["Count"]
    if existing >= 30:
        raise ValueError("this gathering already has 30 family questions")
    tid = f"card#{int(time.time() * 1000)}-{uuid.uuid4().hex[:4]}"
    table.put_item(Item={"sid": sid, "tid": tid, "text": text, "from": who, "at": Decimal(int(time.time()))})
    return {"text": text, "from": who}


def session(sid):
    sid = _clean(sid)
    items = table.query(
        KeyConditionExpression=Key("sid").eq(sid)
    )["Items"]
    turns = [_public(i) for i in items if not i["tid"].startswith("card#")]
    cards = [{"text": i["text"], "from": i.get("from", "")} for i in items if i["tid"].startswith("card#")]
    return turns, cards


def _public(item):
    def url(key):
        if not key:
            return None
        return s3.generate_presigned_url("get_object", Params={"Bucket": BUCKET, "Key": key}, ExpiresIn=86400)

    return {
        "tid": item["tid"], "speaker": item["speaker"], "src": item["src"], "dst": item["dst"],
        "heard": item["heard"], "said": item["said"], "voice": item.get("voice") or None,
        "kind": item.get("kind", "talk"), "title": item.get("title", ""),
        "original_audio": url(item["src_key"]), "translated_audio": url(item.get("out_key")),
    }


def _clean(sid):
    sid = "".join(c for c in (sid or "") if c.isalnum() or c in "-_")[:40]
    if not sid:
        raise ValueError("missing gathering id")
    return sid


def _body(event):
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    return json.loads(raw)


def _json(code, obj):
    return {"statusCode": code, "headers": {"content-type": "application/json"}, "body": json.dumps(obj, ensure_ascii=False)}

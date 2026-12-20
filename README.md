# Fireside

A two-way voice translator for face-to-face conversation. One phone sits between two people; each taps their button and speaks their own language, and the other hears it spoken back in theirs a few seconds later, with a written transcript of both. It handles English and nine Indian languages and works in any browser with no sign-up.

We built it first for the place it matters most: festival gatherings, where grandparents who speak Hindi, Tamil, Kannada or Marathi sit with grandchildren who grew up speaking English. For that, Fireside adds a big-text "your turn" screen in the elder's own script, slower and gentler speech when the elder is listening, questions cousins abroad can send ahead, and a storybook that keeps every answer in the elder's own voice.

![The conversation](docs/conversation.jpg)

![The storybook keepsake](docs/storybook.jpg)

*UI shown with sample text. The demo video shows a real conversation.*

**Live:** https://22ofdxj7vquf5lmjlw35wcmbxq0djrcs.lambda-url.ap-south-1.on.aws/ (no sign-up; allow the microphone)

## Who it's for, and why this season

Priya grew up in Bangalore and speaks English. Her Paati speaks Tamil. Every Pongal, and at every winter wedding, the family is in one room. Priya and Paati smile at each other and say very little. Paati has sixty years of stories, recipes and songs, and nobody in the next generation can follow them.

The winter festival season (Pongal, Christmas, Lohri, Sankranti, the wedding season) is the one time of year the generations are under the same roof. Fireside makes that time count.

## What it does

Fireside sits on one phone between them.

0. **Before the visit.** Priya sends an invite link to the cousins. Arjun in Toronto adds "What was your first Pongal in Chennai like?" and it appears on the phone at the gathering as a card marked "from Arjun".
1. **Ask.** Priya taps a question card, such as "What did your family cook for Pongal?" The cards follow the occasion she picked. Fireside asks Paati in Tamil, out loud and a little slower, so it's easy to follow.
2. **Listen.** Paati taps her own button, which says "பேச தட்டவும்" ("tap to speak") in her script, and answers in Tamil. A few seconds later Priya reads and hears it in English.
3. **Keep.** Every answer is saved with Paati's own recording. At the end of the evening there is a storybook, "Paati's Pongal stories". Each chapter is titled, holds her words in Tamil with the English translation, and has a button to hear her tell it. One tap sends it to family on WhatsApp, and it prints to PDF.

What makes it more than a translator: the conversation becomes a keepsake. Translation apps forget the moment it ends. Fireside keeps her voice.

![Fireside on AWS](docs/architecture.svg)

## How it's built on AWS

Each spoken turn is a single request to one Lambda:

1. The browser records audio and downsamples it to 16 kHz PCM, the format Transcribe streaming takes directly.
2. **Amazon Transcribe streaming** turns her Tamil (or Hindi, Kannada, Marathi, Bengali, Telugu, Punjabi, Gujarati, Malayalam) into text in about the length of the clip. If streaming fails, it falls back to a batch job. A **custom vocabulary** teaches it Tamil festival words. Before we added it, Pongal was heard as கொங்கை and came out as "Congo".
3. **Translation by a frontier language model.** Amazon Translate was our first engine, but on everyday Tamil it was not good enough for a grandmother's stories: "draw a kolam" came out as "put a ball", "moong dal" as "moss", and "sakkarai pongal" as "Pongal puddle". Custom terminology helped only a little. Every direction now goes through a language model with a festival glossary. The code tries **Amazon Bedrock** first; Bedrock isn't enabled on our account, so the live demo uses OpenAI `gpt-5.4-mini`, then `gpt-4.1-mini`. **Amazon Translate** with our custom terminology is the last fallback, so a turn never fails. We benchmarked four models on her real sentences before picking one: all were correct, and `gpt-5.4-mini` answers in about 1.5 s.
4. **A natural voice speaks the translation.** We started with Amazon Polly (Kajal, neural), but it sounded robotic next to current speech models. Spoken translations now use OpenAI `gpt-4o-mini-tts`, with the cedar voice for English and marin for Tamil, Hindi, Kannada and Marathi, and delivery tuned to the listener (slower and gentler when the grandparent is listening). **Amazon Polly** is the fallback for English and Hindi, so a turn never goes silent.
5. **Story titles.** Each of her answers gets a short chapter title for the storybook. The code tries **Amazon Bedrock** (Nova Lite) first. On our account Bedrock returned "Operation not allowed" (model access wasn't enabled in time), so the live demo's titles come from OpenAI `gpt-4o-mini` as a fallback.
6. **Amazon S3** keeps her original recording and the spoken translation, privately, served by presigned links.
7. **Amazon DynamoDB** stores every turn of a gathering. The storybook is a single query.

Where each AWS service is used:

- **Lambda + Function URL:** the page and the API (`src/app.py`, `handler`).
- **Transcribe streaming, with batch fallback:** `stream_to_text` and `speech_to_text`.
- **Translate:** `_finish`.
- **Voice:** `text_to_speech` (natural voice, Amazon Polly fallback).
- **Bedrock, Nova Lite, with an OpenAI fallback:** `story_title`.
- **Transcribe custom vocabulary:** `scripts/create_vocabulary.py`.
- **Translation:** `translate_text` (language model, falling back to Amazon Translate with the custom terminology in `terminology`).
- **S3:** `template.yaml`, `Recordings`.
- **DynamoDB:** `template.yaml`, `Turns` (partition key = gathering, sort key = time), plus the cost meter.
- **SSM Parameter Store:** the OpenAI key as a SecureString.
- **EventBridge Scheduler:** results-day self-destruct (`src/cleanup.py`).
- **AWS SAM (open source):** the whole stack as code, deployed with one command (`template.yaml`, `deploy.ps1`).

### Built to be left running safely

- **Cost guard.** The link is public, so each turn adds its estimated Transcribe, translation, voice and title cost to one atomic DynamoDB counter. At $12 new turns are politely refused. A 30-second turn costs about $0.02.
- **Self-destruct.** At `ExpiryAt` (27 Dec 2026, 20:00 IST) an EventBridge Scheduler job runs a cleanup Lambda. It empties and deletes the buckets, deletes the Tamil vocabulary, the terminologies, the OpenAI key and the deployer IAM user, then deletes the stack. The cleanup role itself has to outlive the deletion, so it is stripped of every permission at the end and left empty (delete it with `aws iam delete-role`). S3 lifecycle rules and an IAM time condition are backstops.
- **Least privilege.** Each Lambda role can touch only its own bucket, table and parameter.

## Tested

`tests/test_app.py` runs the whole backend against in-memory AWS fakes:

- an elder's turn end to end (WAV kept, translated, spoken, titled, stored)
- question cards spoken slower to the elder in Hindi
- Tamil without a voice falling back to text
- SSML escaping
- family questions plus the storybook
- input validation
- the cost cap refusing new turns
- streaming falling back to batch

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Design choices

- **Her turn gets the whole screen.** When a question reaches her, Fireside opens a full-screen sheet. It shows "உங்கள் முறை" ("your turn"), the question in huge type in her script, and one large mic button labelled in Tamil. She never has to read English or find a small control.

  ![Her turn, in her script](docs/elder-turn.jpg)

- **The app always says whose turn it is.** The next speaker's button glows, with a plain line underneath: "Pass the phone to Paati. It's her turn."
- **No sign-up and no app install.** Open the link and allow the microphone. A gathering is identified by its link.
- **Big translated text for the elder**, a live recording timer and level meter, and plain status messages ("Understanding Paati... 3s").
- **Her real voice is always one tap away.** Translated voices are labelled as AI-generated.

## Language support, honestly

Transcription and translation cover all ten languages. The natural voice speaks English, Hindi, Tamil, Kannada and Marathi; Bengali, Telugu, Punjabi, Gujarati and Malayalam are shown as text only for now.

## Run it

```powershell
python -m venv .venv
.\.venv\Scripts\pip install aws-sam-cli awscli boto3
# put AWS keys and (optionally) an OpenAI key in .env, then:
.\.venv\Scripts\python.exe scripts\env_setup.py
.\deploy.ps1
```

The deploy prints `AppUrl`. Open it on a phone, allow the microphone, pick the elder's language and the occasion.

## What's next

- A family voice, so the translation sounds like her (Polly custom voices, with her consent).
- Voices for the five text-only languages as they become available.

## Measured on the live deployment (20 Dec 2026)

- **Real Hindi speech, 8.8 s of audio:** transcribed with streaming, translated, spoken back and titled in about 6–9 s end to end.
- **Real Tamil speech, about 10 s of audio:** done in about 4–6 s. Streaming transcription took 3.4–4.1 s.
- **Question card to Hindi** (Polly): 0.6–0.9 s. **To Tamil** (OpenAI voice): about 2 s.
- **Cleanup dry run:** lists both buckets, the vocabulary, both terminologies, the OpenAI key, the deployer user and the stack. The schedule is enabled.

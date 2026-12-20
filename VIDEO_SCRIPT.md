# Fireside demo video (target 2:50)

Judges watch only this video, sometimes muted, so every key line also appears as an on-screen caption (in quotes below). Each section is labelled with the criterion it scores.

You need a Tamil- or Hindi-speaking grandparent or relative for about 5 minutes. Record the real conversation first, then the voiceover.

**0:00-0:18 Idea and impact: who and why this season**
Shot: the grandparent at a festive table, with diyas, kolam or a Christmas tree in the background.
Caption: "Paati has 60 years of Pongal stories. I understand one word in five."
Voiceover (make it true for whoever records): "Every Pongal my Paati tells stories in Tamil. I grew up in Bangalore. This winter I didn't want to just nod along."

**0:18-0:30 Design and usability: setup in one screen**
Screen recording, phone mirrored: pick Paati / Tamil, Me / English, and Pongal. The setup folds into one line.
Caption: "No app. No sign-up. One phone between us."

**0:30-1:30 Execution: the real conversation, uncut**
1. Tap "What did your family cook for Pongal?" Fireside asks her in Tamil. Show her face as she hears her own language.
   Caption: "Tap a question, it's asked in her language"
2. Point at her button, which reads "பேச தட்டவும்". She taps it and answers for about 20 seconds. Show the timer and level meter. She taps again.
3. The English appears and is read aloud within seconds. Keep the real wait in, without speeding it up.
   Caption: "Her Tamil, my English, a few seconds apart"
4. You reply by voice ("Can you teach me next week?"). It's spoken to her in Tamil, and she laughs or answers.

**1:30-1:55 Idea and impact: what makes it worth sharing**
Open the storybook: "Paati's Pongal stories", with an AI-titled chapter, her Tamil, the English, and "Hear Paati tell it" playing her real voice. Tap "Send to family", and WhatsApp opens with the link.
Caption: "Her words, in her voice, kept for the family"
Voiceover: "Translation apps forget the moment the call ends. Fireside keeps it."

**1:55-2:35 Built on AWS: where AWS fits**
Show `docs/architecture.svg` full screen and highlight each box as you name it.
Voiceover: "Each turn is one Lambda. Amazon Transcribe streaming, with a custom vocabulary so it hears 'Pongal' and 'kolam', turns her Tamil into text. A frontier language model with a festival glossary translates it, with Amazon Translate as the fallback, and Amazon Polly speaks it. Her recording goes to S3, and every turn goes to DynamoDB, which is the storybook. It's one SAM template, with a cost meter, and it deletes itself on results day."
Quick cuts:
- The CloudWatch log line `stt=streaming lang=ta secs=...`
- The DynamoDB table with turns in it
- `template.yaml` scrolling
Caption: "Transcribe, Translate, Polly, Lambda, S3, DynamoDB, Scheduler. One SAM template."

**2:35-2:50 Close**
Caption: "10 Indian languages. Built for Winter Hacks."
Voiceover: "Next: her own voice, with her consent, so the translation sounds like Paati."
End card: Fireside, the repo link, and the live link.

## Recording checklist

- The phone is on Do Not Disturb, at full volume, in a quiet room.
- Do one test turn before rolling, so Lambda is already warm.
- Record the phone screen with the built-in recorder, and film the grandparent separately on a second phone.
- Keep it under 3:00. Upload as unlisted on YouTube and check it plays in a private window.
- Put the same link in the submission form and the README.

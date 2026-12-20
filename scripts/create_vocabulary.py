"""Create (or refresh) the Amazon Transcribe custom vocabulary for Tamil festival words.

Run by deploy.ps1. Deleted on results day by src/cleanup.py.
"""
import sys
import time

import boto3

profile, region = (sys.argv[1:3] + ["winter", "ap-south-1"])[:2]
tr = boto3.Session(profile_name=profile, region_name=region).client("transcribe")
NAME = "fireside-ta"
PHRASES = ["பொங்கல்", "கோலம்", "கோலங்கள்", "முற்றம்", "முற்றத்தில்", "பாட்டி", "தாத்தா",
           "சர்க்கரை-பொங்கல்", "தீபாவளி", "கார்த்திகை", "மார்கழி"]
try:
    state = tr.get_vocabulary(VocabularyName=NAME)["VocabularyState"]
except tr.exceptions.NotFoundException:
    tr.create_vocabulary(VocabularyName=NAME, LanguageCode="ta-IN", Phrases=PHRASES)
    state = "PENDING"
while state == "PENDING":
    time.sleep(10)
    state = tr.get_vocabulary(VocabularyName=NAME)["VocabularyState"]
print("vocabulary", NAME, state)

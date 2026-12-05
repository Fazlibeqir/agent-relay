# Azure neural voices for Talk (#53)

Talk can read replies with Microsoft Azure AI Speech voices, on **your own Azure Speech resource**. It is off unless you choose it, and Agent Relay ships no shared key and no shared speech budget.

## Setting it up (also shown in the app, under Talk > Voice > Azure neural voice)

1. Sign in to the Azure portal (a free Azure account is enough) and create a **Speech** resource. Choose the pricing tier **Free (F0)** and a region close to you.
2. Open the resource, then **Keys and Endpoint**. Copy **KEY 1** and the **Location/Region** (for example `westeurope`).
3. In Talk, choose the voice **Azure neural voice**, paste the name, region and key, and press **Connect and test**. The test asks the resource for its voice list; that is free and uses no characters.

Microsoft's guide: <https://learn.microsoft.com/en-us/azure/ai-services/speech-service/get-started-text-to-speech>

## What it does

- Each sentence of a reply goes straight from this computer to **your** resource (`https://<region>.tts.speech.microsoft.com`), as SSML, and comes back as audio (24 kHz MP3). The next sentences are asked for while the current one plays, so streaming replies are spoken from the first finished sentence. What you say is never sent to Azure (speech recognition is unchanged).
- Voices: Albanian Anila and Ilir, Macedonian Marija and Aleksandar, English Emma (multilingual), Ava (multilingual) or Jenny. Agent Relay reads the voice list of **your** resource and uses a voice only if the resource offers it; Macedonian, for example, is reported as unavailable instead of being guessed. Other reply languages are read with the English multilingual voice.
- **Usage.** Agent Relay counts the characters it sent, per resource and per month, and stops at the monthly limit you set (default 400,000, under the 500,000 the F0 tier allows). Azure's own allowance is the real one: the count here is an estimate from this computer only, and does not see use from other programs or other computers on the same resource.
- **Limits and failures.** If the limit you set is reached, Azure reports its own limit (HTTP 429), the key is refused, or Azure is unreachable, speech pauses with the reason in plain words and the reply stays on screen as text. **Try again** lifts the pause. Nothing falls back to a Windows voice, and nothing switches to a paid tier.
- **Controls.** The read-aloud checkbox mutes it, **Stop voice** and pressing Space (hold to talk) stop it at once, and the microphone is paused while the voice speaks and resumes cleanly afterwards, also after a failure.
- **More than one resource.** Connect several (for example personal and work). Each has its own key, region, limit, count and pause; one is in use. A limit or error on one does not touch another.

## Where the key is kept

Only on this computer, outside every project: encrypted for the signed-in Windows user (DPAPI) in `azure-speech.keys` in the app's data folder (on other systems the same file, readable only by the user, without encryption). It is not in `azure-speech.json` (settings), the usage file, any log, any error message, the status the page reads, or an export. It is sent only in the `Ocp-Apim-Subscription-Key` header to your own region's endpoint. **Disconnect** deletes the key, the count and the resource from this computer (nothing changes in your Azure account).

## Tested, and not tested

Tested with Azure replaced by a recorder (`tests/test_azure_speech.py`): connecting and validation, the key never appearing in files or answers, the request (URL, headers, SSML escaping), counting, the monthly limit, a new month, Azure's limit / refused key / outage / no connection, pauses and retry, two resources with their own limits, the local HTTP routes, and the page wiring. The Talk page was driven in the built-in browser against a fake Azure (connect, test, speak, limit message, Try again).

**Not done, because it needs your Azure key:** a real call to Azure, so the real voice names on your resource, real pronunciation, real time to first audio and real quota behaviour are unchecked, and no audio samples were recorded in the three languages for approval. Once a key is connected these can be checked on the real thing; until then #53's trial boxes stay open.

## Offline voices

Not part of this: #34 tracks offline voice research.

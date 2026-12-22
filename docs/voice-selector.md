# Named reply voices in the web chat

Optional. Configure OPENJARVIS_API_KEY and ELEVENLABS_API_KEY on the server.
Set OPENJARVIS_VOICE_JARVIS and/or OPENJARVIS_VOICE_DANIELA to the corresponding
20-character ElevenLabs voice IDs. Keep credentials out of git and the browser.
The first configured profile (JARVIS first) is the default. Health indicates
configuration only. Verify access with a short playback before enabling autoplay.

Enable voice output in Settings and pick a voice. Playback sends the spoken
reply to ElevenLabs and uses credits. Autoplay sends each completed reply.
Keep it off for manual control. Replies over 1500 characters after pronunciation
processing are rejected without synthesis. This is not a monthly budget limit.

Type or dictate “Jarvis, cambia a Daniela” or “Switch to Jarvis” and press
Send. Only standalone commands are handled locally after transcription.
Microphone transcription uses the existing speech provider. Selection is saved
per browser. Test both Spanish and English replies, refresh and verify the
selection. Mobile browsers may require tapping play.

Remove both voice variables and redeploy to return to regular TTS discovery.
Remove the ElevenLabs key too if the provider should no longer be available.

'''Manga recap mode: uploaded panels + narration/music -> vertical video.

Deliberately separate from the YouTube Shorts pipeline. It reuses only
shared primitives (auth, FFmpeg lookup, SRT burning, faster-whisper).
'''

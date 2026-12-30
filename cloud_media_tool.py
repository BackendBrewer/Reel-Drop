#!/usr/local/bin/python
"""Render worker wrapper: FFmpeg/ffprobe may only open generated local media."""
import os
import sys
from pathlib import Path

FORMATS = 'mov,matroska,webm,avi,flv,mpegts,mpeg,asf,ogg,aac,mp3,flac,wav,ac3,eac3,opus,webvtt'
GUARDS = ['-protocol_whitelist','file,pipe','-format_whitelist',FORMATS]

def check_path(value):
    if value.startswith('file:'):
        value = value[5:]
    path = Path(value).resolve()
    if path.parent != Path.cwd().resolve() or not path.name.startswith('clip.'):
        raise ValueError('Cloud media tools accept only local files produced by the worker.')

def guarded_args(tool, args):
    if args and all(a in ('-version', '-hide_banner', '-bsfs', '-formats', '-protocols', '-encoders', '-decoders', '-muxers', '-demuxers', '-codecs') for a in args):
        return args
    result = []
    i = 0
    inputs = 0
    while i < len(args):
        value = args[i]
        if value in ('-protocol_whitelist','-format_whitelist'):
            i += 2
            continue
        if value == '-i':
            if i + 1 >= len(args): raise ValueError('Missing media input.')
            check_path(args[i+1])
            result.extend(GUARDS + [value, args[i+1]])
            inputs += 1
            i += 2
            continue
        result.append(value)
        i += 1
    if tool == 'ffprobe' and not inputs and result:
        check_path(result[-1])
        result[-1:-1] = GUARDS
        inputs = 1
    if not inputs:
        raise ValueError('Cloud media tools require a local input.')
    if tool == 'ffmpeg':
        check_path(result[-1])
    return result

if __name__ == '__main__':
    tool = Path(sys.argv[0]).name
    if tool not in ('ffmpeg','ffprobe'):
        raise SystemExit('Unknown media tool.')
    try:
        args = guarded_args(tool, sys.argv[1:])
    except (ValueError, OSError) as error:
        raise SystemExit(str(error))
    binary = '/usr/bin/' + tool
    os.execv(binary, [binary, *args])

#!/bin/bash
DIR="$(cd "$(dirname "$0")" && pwd)"

case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*)
        exec "$DIR/venv-stt-flow/Scripts/stt-flow.exe" "$@"
        ;;
    *)
        exec "$DIR/venv-stt-flow/bin/stt-flow" "$@"
        ;;
esac

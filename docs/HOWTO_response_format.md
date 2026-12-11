# How to customize the STT response format

By default the client extracts the transcription from `data["text"]` (a JSON
response like `{"text": "hello"}`). If your STT server returns a different
structure, point it at the right field with one of these config keys.

## Inline format (config.json)

Add a dot-separated path in your `config.json`. For example if your key is nested in `transcript` wihtin `result`:

```json
{
  "stt_response_format": "result.transcript"
}
```

The value is a dot-separated path walked into the JSON response.

## File-based format

If the path is long or awkward to quote in JSON, put it in a plain text file
and reference it instead:

```json
{
  "stt_response_format_file": "~/.config/stt-flow/response_format.txt"
}
```

The file should contain just the path expression, e.g.:

```
result[0].alternatives[0].transcript
```

When both keys are set, the file wins.

## Path syntax

| Expression | Means |
|---|---|
| `text` | `data["text"]` |
| `result.text` | `data["result"]["text"]` |
| `results[0].alternatives[0].text` | `data["results"][0]["alternatives"][0]["text"]` |
| `"."` | Use the entire response as-is (bare string, no JSON object) |

Key names can contain any characters except `.`, `[`, `]` — hyphens, spaces,
and underscores all work.

## Bare string response

If your STT server returns just `"hello"` (a bare JSON string, not an object),
set the format to `"."`:

```json
{
  "stt_response_format": "."
}
```

The special value `"."` is normalised to an empty path at startup, which tells
the extractor to return the whole response unchanged.

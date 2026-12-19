Build-time copy of locally trained embedding models (e.g. the fine-tuned
`arctic-s-ft-v1` from `eval/finetune.py`). The deploy workflow fills this
directory from `s3://<corpus bucket>/models/` before building the gateway
image, which copies it to `/opt/local-models`; `EMBEDDING_MODEL=local:<name>`
selects one. Model files are not committed (see .gitignore).

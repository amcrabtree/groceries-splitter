# Groceries Splitter

Photo of receipts → Claude sorts items into shared / Jason / Angela → you correct it → Venmo amount.

## Run
Add `ANTHROPIC_API_KEY=sk-ant-...` to a `.env` file, then:
```
make run
```

## Deploy
Push to GitHub, create the app on Streamlit Community Cloud (main file `app.py`), and add `ANTHROPIC_API_KEY` under Secrets. Keep the app private.

## Rules
Edit `default_rules.md` to change the defaults. Edits made in the app are lost on restart, so paste them into that file to keep them.

# infra/

Modal app, GPU image and version pins (`images.py`, M1-INT-07), worker entry points. Owner: Integration.

## Backend on Modal (`modal_app.py`, M1-INT-04)

CPU only, `min_containers=0` (scales to zero). Deployed providers are `modal` (§5.6).

One-time secrets (values never go in the repo or chat):

```
python -m modal secret create second-look-supabase DATABASE_URL=<Supabase session pooler URL>
python -m modal secret create second-look-demo DEMO_TOKEN=<token>
```

Make the token with `python -c "import secrets; print(secrets.token_urlsafe(24))"` and put the same value in the app's `EXPO_PUBLIC_DEMO_TOKEN`. It is treated as public (§10); rotate it after the event. The backend refuses to start with the local value `dev-only`.

Deploy from the repo root (on Windows set `PYTHONUTF8=1` first):

```
python -m modal deploy infra/modal_app.py
curl https://<workspace>--second-look-api.modal.run/api/v1/health
```

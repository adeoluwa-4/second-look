# Second Look

A Hack K-State prototype to help people find belongings using camera sightings and a voice or text question.

The goal is to return the most recent recorded sighting, such as “I last saw your keys on the kitchen table at 2:53 p.m.” The app should never invent a location or present an old sighting as the object's current location.

## Team integration

- Vision detects objects and produces sightings.
- Storage keeps item names, human-readable locations, and timezone-aware sighting timestamps.
- Voice captures a question, identifies the requested item, looks up the most recent sighting, and speaks the answer.
- Backend and integration connect these pieces. Exact technology choices and ownership remain open.

A sighting contract to discuss:

```json
{"item_name":"keys","location_description":"on the kitchen table","last_seen_at":"2026-12-05T14:53:00-06:00"}
```

Only use sample data with permission. Do not commit recordings, face images, secrets, or model weights. Keep this repository focused on new hackathon work.

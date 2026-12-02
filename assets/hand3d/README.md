# hand3d

- `hand_right.glb`: the WebXR generic hand, right hand. Source: `immersive-web/webxr-input-profiles`, path `packages/assets/profiles/generic-hand/right.glb`. MIT license, copyright (c) 2019 Amazon (see `LICENSE-webxr-input-profiles.md`).
  - It is a skinned mesh (1360 vertices, 25 joints). `views/hand3d.py` poses it from MediaPipe's 21 landmarks and draws it in grey with QPainter. A left hand is drawn by mirroring the right one.
- `preset_hands.json`: the poses and motion clips used for the preset illustrations (grip, open hand, index tap, middle tap, scroll pose, open/close).
  - The data comes from the developer's own recordings (normalised landmarks only, no pictures). It is made by `scripts/make_hand_presets.py`.
- `preset_hands.json` also has `gestures`: the 7 built-in MediaPipe gestures. Nobody recorded them; `scripts/synth_gestures.py` made them from the recorded open hand by bending its fingers joint by joint (real bone proportions). Thumb up / down are turned so the thumb points up / down on screen.

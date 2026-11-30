# Original synthetic floorplan

`synthetic_apartment.json` is an original hand-authored five-room apartment:
9.4 m by 6.7 m, with a living room, kitchen, bedroom, study and bathroom. It was
drawn specifically for this repository without using an external floorplan
dataset or image. The JPG and metric truth sidecar are rendered with Pillow.

The matching regression fixtures in `tests/fixtures/floorplan/` contain a
simulated visual observation and real OpenCV wall-line detections from this
image. The observation is not a recorded VLM response. The geometry intentionally
retains raw floating point room boundaries beside rounded topology, so the
tests exercise the millimeter precision contract and reject out-of-range
adjacency intervals.

Regenerate the full fixture with Pillow, NumPy and OpenCV installed:

```sh
python examples/floorplan/generate_synthetic_fixture.py
```

To render only the image and truth sidecar:

```sh
python tools/floorplan/render_sample_floorplan.py \
  --input examples/floorplan/synthetic_apartment.json \
  --output examples/floorplan/synthetic_apartment.jpg --pixels-per-meter 73
```

Fonts and OpenCV versions can change rendered bytes or detected subpixel
centerlines. Regenerate the image, truth and replay evidence together.

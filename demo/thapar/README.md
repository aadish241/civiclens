# Thapar demo rehearsal

These five fictional cases are stored in the live CivicLens database under `aadish241@gmail.com`, in Ward W-01 near Thapar, Patiala. The stages and audit events are prepared examples. The seven photos were generated for this demo.

| Ticket prefix | Case | Stage at setup | Evidence |
| --- | --- | --- | --- |
| `dd9afb4c` | Pothole on the campus approach | Assigned | [Road photo](pothole.jpg) |
| `a9b5ac56` | Leaking supply pipe beside a paved verge | In Progress | [Pipe photo](water-leak.jpg) |
| `d70335f0` | Damaged streetlight on a walking route | Escalated | [Streetlight photo](streetlight.jpg) |
| `05d734bb` | Overflowing bin on a footpath | Resolved | [Before cleanup](garbage.jpg) · [After cleanup](garbage-after.jpg) |
| `43e21f8a` | Broken concrete drain cover | Closed | [Before repair](drain-cover.jpg) · [After repair](drain-cover-after.jpg) |

## Walkthrough for December 4

1. Keep the laptop awake with Expo and FastAPI running. On the phone, open the [Expo Go QR](../../civiclens-app/.expo/sdk58-preview.png), sign in as the reporting account and pull down in **My Reports**. Open the resolved bin case and check that both photos load.
2. On the laptop, sign into the [admin dashboard](http://127.0.0.1:8000/admin/) and select **7 days**. Match the short IDs in **Latest complaints** to the table. The dashboard also includes other real submissions in the selected period.
3. During the presentation, start a fresh phone submission with a clear photo of a civic issue inside the supported ward. Show the escalated streetlight and the resolved bin while it processes. Return to the new ticket, then refresh the dashboard and match its ID. One live Gemini check on the pothole image took 39.5 seconds and classified it as `pothole` with medium severity and 0.98 confidence. [Recorded model response](pothole-assessment.json)
4. Rehearse any live **Confirm** or **Dispute** action on the presentation network using a separate resolved test ticket. These actions require a connection from the phone to FastAPI. The Expo tunnel serves the app bundle, and the backend currently listens on the laptop's loopback address. The closed drain-cover ticket already illustrates the outcome of confirmation.

## Image generation prompts

The built-in ImageGen tool produced the images. Each original used the following shared opening followed by its subject prompt.

> Photorealistic natural, square smartphone documentary photograph for a clearly labeled fictional CivicLens software demo. Generic streetscape consistent with Patiala, Punjab, India near Thapar/Bhadson Road. No people, identifiable signs, readable text, numbers, logos, UI, captions or collage. One clear main subject, normal phone lens, no dramatic grading.

- [pothole.jpg](pothole.jpg) — A single wide shallow pothole in bitumen with a broken rim, exposed aggregate and a little standing water on the edge of a tree-lined campus approach road. Frame low looking diagonally across the lane, ochre brick boundary far behind.
- [water-leak.jpg](water-leak.jpg) — A leaking roadside water-supply pipe joint, exposed beside a concrete meter chamber. A thin stream is visibly escaping the joint and running onto a brick-paved verge, late morning.
- [streetlight.jpg](streetlight.jpg) — At blue hour, a single visibly damaged, unlit LED streetlight with a tilted lamp head on its pole in the foreground; another working warm streetlight farther along the same otherwise empty campus-side lane.
- [garbage.jpg](garbage.jpg) — Before cleanup: mixed commuter litter, cups and wrappers spilling out of a square green public bin onto a pale interlocking-paver footpath. The bin stands against a low unpainted red brick wall with a single neem tree to the right. Frame straight on from two metres, diffuse midday light.
- [drain-cover.jpg](drain-cover.jpg) — Before repair: a rectangular concrete roadside drain covering with a broken corner and a gap on a grey-paver sidewalk beside a faded yellow plaster boundary wall. Empty residential lane at upper left. Frame angled down from waist height in overcast soft light.

The two after photos used their corresponding before photos as references.

- [garbage-after.jpg](garbage-after.jpg) — Create the illustrative after-cleanup photo for the same software demo. Keep the exact same bin, tree, wall and camera angle. Remove the trash inside the bin and all cups, wrappers and bags from the ground; leave a few natural leaves. No new text, people or graphics.
- [drain-cover-after.jpg](drain-cover-after.jpg) — Create the illustrative after-repair photo for this same software demo. Replace ONLY the broken concrete drain cover with a fully intact flush-fitting concrete cover, retaining narrow drainage slots and NO broken corner or exposed gap. Match the same sidewalk, wall, trees, light, framing. No people, graphics or text.

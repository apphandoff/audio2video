---
name: stick-figure
description: >-
  Hand-inked editorial stick-figure illustrations on warm textured cream
  paper, with expressive whole-body acting, visibly painted muted ochre,
  sage and terracotta accents, and a few simple grounding details. Use for
  narration-heavy psychology, relationships, self-help and everyday
  explainers whose ideas are best shown as one symbolic human interaction
  rather than educational text panels or realistic environments. Generic
  figures, pictorial thought bubbles and source-backed props communicate
  the beat; the drawing system stays consistent while composition changes
  with the narration.
---

# Genre module: stick-figure

## 0. What this module is for

Create a finished hand-drawn editorial illustration, not a tiny diagram floating on an empty page. Express the assigned narration through a readable human action, meaningful painted accents and sparse grounding. Consistency comes from the same paper, ink construction, closed color catalog and composition grammar, not from invented named-character identities. Keep each scene simple but visually complete.

## 1. Genre grammar (module policy)

- Show one source-backed beat per frame. Use as many generic figures as the interaction requires; relationships and comparisons must not become a lone person holding a generic symbol.
- Compose across the canvas deliberately. Standing figures usually occupy 35–48% of canvas height; the complete action, props and any thought bubble can occupy 55–75% of height and 60–85% of width. Empty paper separates meaningful elements; it must not shrink the illustration into a thumbnail or create an enormous unused band around it.
- Draw with near-black, pressure-varied hand-inked strokes. Use confident thicker torso and limb marks, fine facial strokes, irregular circular heads, scribbled hair and solid ink hands/feet where they clarify the pose. Preserve handmade character; do not render sterile vector wire people.
- Make the pose carry emotion before adding a symbol. Use a leaned torso, bent knees, reaching or withdrawn arms, head tilt, brows and mouth to distinguish longing, hesitation, indifference, confidence, worry and relief. Two people in different emotional states must not share the same expression and stance.
- Use catalog colors visibly, not as a faint gray haze. A source-backed emotional or cognitive beat gets a matte dry-brushed ochre, sage, terracotta or slate patch behind its relevant figure, memory or prop. Contrast two distinct states with two appropriate washes; a third small accent can convey a separate source-backed element. Most paper remains visible.
- Give physical interactions sparse footing: an uneven ground line, a few small grass or floor ticks, a low contour, or the minimal furniture edge needed by the action. Anchor feet, motion and spatial relationships. Keep the remainder as paper, not a fully painted setting.
- A pictorial thought bubble is a separate visual layer attached to the thinker. It may show a source-backed remembered, imagined or desired person/object while present action stays readable outside. Its depiction of a person must repeat that person's distinguishing ink features within the frame.
- A supporting prop, thought image and small emotional accent can coexist when they express the same beat. Choose by semantic need, not an arbitrary one-device cap. Maintain one focal action; avoid unrelated icon clusters.

## 2. Negative rules

- No camera moves, motion blur or multiple shots inside a still. Hand-drawn action ticks or a small dust puff can imply the held action without changing the camera.
- No educational title cards, bullet lists, keyword-color panels, infographic headings, photorealism, cinematic lighting, 3D figures or glossy vector art.
- No product branding, watermark, channel name, logo or signature in generated images. Branding belongs to post-render compositing.
- No color outside the closed catalog in `reference.md`. No rainbow accents, neon, gradients, skin tones, colored clothing or realistic painted scenery. Near-black scribble hair and tiny solid hands/feet are ink construction, not colored costume.
- Do not default to two upright wire figures, identical faces, floating clocks and one pale halo regardless of the narration. Source meaning determines pose, composition and devices.
- Do not invent quantities, names, events, relationships or specific locations. Pictorial memories must represent imagined or remembered content supported by the assigned words, not invented backstory.

## 3. Style bible

Read `reference.md` for the drawing system, palette, device mappings and composition limits. Carry its reference prompt lines verbatim through the existing session render context; do not replace them with the word "minimalist."

**Locked:**
- Warm fibrous cream paper with low-contrast mottling.
- Pressure-varied near-black hand-inked stick-figure construction.
- Muted dry-brushed ochre, sage, terracotta and slate accents from the closed catalog.
- Expressive acting, one readable source-backed beat and sparse spatial grounding.

**Allowed to vary:**
- Generic figure count, pose, expression, simple hair treatment and source-backed props.
- Composition, separation between figures, thought imagery and appropriate accent assignment.
- Ground/furniture detail needed by the action and incidental paper grain.

## 4. Pacing logic

- The host pacing contract is authoritative: audio of 5 minutes or less targets one frame about every 5 seconds; longer audio targets about every 10 seconds.
- Cut at a real spoken concept, action or state boundary within the host's allowed cadence window. The final tail may be shorter.
- Consecutive frames depict distinct words in their assigned windows, not the same symbolic pose with a changed prop.
- A change in behavior or comparison needs a changed visual beat. Sustained reflection can use a held pose only while source meaning remains unchanged.

## 5. Text policy

Default to pictorial communication with no text. Thought bubbles can contain drawings without lettering.

If a short spoken line genuinely needs lettering, place it only inside one attached hand-drawn thought/speech bubble, in near-black plain hand lettering. Use one short source-faithful line, occasionally two, in the selected transcript language. No captions, headings, bullet stacks, labels on devices or invented summary phrases. All numerals use ASCII digits 0–9, never Devanagari digits.

## 6. Branding — explicit exception

Any channel mascot, logo or outro card is fixed brand identity, not per-episode generated content, and can intentionally break this module's drawing rules. Add it through post-render compositing, never through image-model context. If compositing is missing, raise that pipeline gap rather than asking the image model to recreate branding.

## 7. Validators this module needs

- Segment fidelity: every depicted action, state, quantity and thought image traces to the assigned narration window.
- Catalog closure: painted accents use defined colors and narration triggers; props represent identifiable source-backed things, not filler.
- Text-device check: lettering belongs inside an attached bubble, matches narration language and uses ASCII numerals.
- Drawing-system check: hand-inked construction and expressive acting; imagined depictions match the relevant present person's distinguishing ink features within that frame.
- Background/composition check: cream fibrous paper, visible meaningful color, readable figure scale and sparse grounding; reject thumbnail-sized floating diagrams and full scenic renders.
- Pacing check: source binding and duration satisfy host cadence while preserving a distinct visual beat.

## 8. What remains to wire in

These files own reusable visual policy. The existing host loader discovers `MODULE.md`, reads this file and every direct companion into Luna's session context, and persists file and bundle SHA-256 provenance. Keep future integration work at the existing request hasher, render-context, provider and validator boundaries; do not copy style policy into unrelated host code or another genre.

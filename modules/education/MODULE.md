---
name: education
description: Source-faithful educational visual slides for fact-dense narration, explanations, comparisons, sequences, measurements, and mechanisms; use when the viewer must understand explicit relationships and retain exact claims through a calm 16:9 teaching composition with readable text, scene-native explanatory apparatus, concept-specific visuals, and no invented facts.
---

# Genre module: education

## 0. What this module is for

This module turns a lesson into a clear visual explanation in which every important visible element is evidence for the assigned source segment. The deck remains calm and coherent while its construction changes with the shape of the facts: a process becomes a sequence, a comparison becomes a linked comparison, and a measured relationship becomes an anchored scale or boundary. The identity lock is the educational drawing system, the physical world, the scale relationships, the text contract, and the concept-specific apparatus; recurring named entities receive additional source-backed continuity locks when the lesson requires them.

## 1. Genre grammar (module policy)

- Build one polished 16:9 educational frame with a coherent physical world, readable hierarchy, and a source-backed visual anchor.
- Use deep-navy base tone 0A1A33 and warm-gold emphasis FFCF4D as the stable product anchors; derive the secondary local palette from the concept, setting, material, light, and source mood.
- Choose the construction from the facts: use a process chain for ordered steps, a comparison for explicit contrasts, an axis or boundary for measured positions, a connected system for relationships, and a focused scene for one concrete mechanism.
- Anchor every named entity to the real axis, layer, order, distance, scale, or position stated by the source; do not float entities in approximate space.
- Use proportional size or distance for unequal real magnitudes; use uniform size only when the source is explicitly symbolic or ordinal.
- Keep distinct source claims as distinct, scannable lines when text is authorized; never compress facts to make the frame look cleaner.
- Build explanatory apparatus before atmosphere. Scales, boundaries, connectors, ordered stages, and causal marks remain visible after the scene is composed.
- Use one small, identifiable visual mark per factual relationship only when it depicts a real thing tied to the assigned concept; omit decorative filler.
- Remove the per-bullet illustration column from split_teach. The text stack owns the left reading path; the optional source-backed sequence chain sits directly below the body facts and aligns to the text block.
- Keep full_scene as one continuous world. Text, apparatus, subject, light, perspective, and annotations share one camera and one physical space.
- Render the supplied language, qualifiers, numbers, and source-native labels exactly; preserve uncertainty instead of turning it into an unsupported absolute.

## 2. Negative rules

- Do not invent a person, object, place, quantity, label, causal event, or certainty not supported by the assigned source window.
- Do not use a generic science glyph, orbit ring, decorative icon, or repeated stock scene when the source names a specific thing.
- Do not draw unequal magnitudes as equal when the source gives a real scale or quantity.
- Do not use a wrong device for a quantity: a duration needs a timekeeper, a spatial position needs a scale, a count needs counted marks or objects, and a sequence needs ordered stages.
- Do not add a per-bullet icon or companion illustration to split_teach; do not add a sequence chain unless the source contains an ordered sequence.
- Do not import cinematic-storyboard continuity, title-card behavior, poster panels, or unrelated genre scaffolding into this module.
- Do not add a watermark, logo, channel tag, or brand asset through the image model; branding is a later compositing operation.
- Do not add a color outside the reference catalog without a recurring source pattern that earns it.
- Do not use Devanagari digits when the product numeric contract requires English digits.
- Do not hide the explanatory apparatus behind atmosphere, crop a required endpoint, or fill a blank region with unrelated objects.

## 3. Style bible

Read reference.md verbatim into every frame request's ACTIVE REFERENCES / VERBATIM LOCKS field. It contains the canvas formula, explanatory construction rules, closed palette vocabulary, narration-pattern devices, and composition defaults.

**Locked:**

- canvas and base visual anchors;
- source language, exact facts, qualifiers, and numeric values;
- one-camera physical relationships;
- construction chosen for the fact shape;
- text hierarchy and split_teach sequence placement;
- cataloged colors and matching quantity devices.

**Allowed to vary per frame:**

- local secondary palette and material treatment when the concept earns it;
- construction family, camera distance, and subject placement when the source beat changes;
- source-backed state, weather, light, and pose;
- the amount of explanatory apparatus required by the facts;
- paper, terrain, atmospheric, or material texture that carries no new claim.

## 4. Pacing logic

- Give one frame only the facts that belong to one coherent source beat; split when the subject, causal relationship, or emotional temperature changes.
- Give rapid enumerations one frame per meaningful item or a compact source-backed sequence; do not flatten a list into one overloaded poster.
- Hold an abstract explanation while it remains one idea, but re-check any single hold approaching roughly 20–25 seconds for a missing visual beat.
- Trigger a cut at a concept boundary, not at an arbitrary timer and not merely because one outline node exists.
- Use a longer hold only when the narration remains one unbroken relationship and the frame still carries enough readable evidence for the entire interval.

## 5. Text policy

In-image text is allowed only through the selected educational scaffold and scene-native annotation devices. The text must be exact supplied source language or an exact supplied label; each distinct factual bullet remains a separate line, and a full_scene annotation must attach to the real subject or matching device. Split_teach uses one heading, one plain bridge sentence, and the factual body stack; it has no per-bullet icon column, and its optional sequence chain sits below the body facts. No captions, invented summary headings, decorative typography, or extra explanatory text may appear elsewhere.

## 6. Branding — explicit exception

Any channel mascot, logo, or outro card is fixed brand identity, not per-episode generated content, and it is expected to break this module's own visual rules on purpose. Branding belongs to post-render compositing, never to the image-model context. If no compositing step exists, flag that as a pipeline gap for the team instead of prompting the image model to draw the brand asset.

## 7. Validators this module needs

- **Segment fidelity:** every visible claim, label, number, and causal event must trace to exact words in the assigned source window.
- **Quantity-device check:** classify each quantity and reject a missing, changed, bare, or mismatched scene-native device.
- **Text-scaffold check:** reject extra text, compressed distinct claims, per-bullet icons, or a sequence chain in the wrong position.
- **Identity-and-scale check:** reject an entity that changes identity, scale, layer, order, or physical state without source-backed change.
- **Concept-specific visual check:** reject generic icons, generic domain scenes, and decorative marks that cannot be named as a real source-tied thing.
- **Palette-catalog check:** reject uncataloged colors and deck-wide palette collapse that ignores the local concept.
- **Environment-and-camera check:** reject mixed perspective, disconnected panels, impossible lighting, or a cropped required relationship.
- **Pacing check:** flag a static hold approaching roughly 20–25 seconds without a documented single-idea reason.

## 8. What remains to wire in

The host integration contract is already active: the application discovers this folder by `MODULE.md`, uses the YAML `name` for selection labels, carries this file and every direct companion file into the session Luna/render context, and persists per-file plus bundle SHA-256 provenance. Future changes belong at the host's existing planning, validation, or rendering boundaries; do not bypass this folder contract or add education-only behavior to another module.

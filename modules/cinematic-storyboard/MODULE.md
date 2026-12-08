---
name: cinematic-storyboard
description: Full-bleed cinematic graphic-novel storyboard frames for narration-heavy continuous stories with recurring people, places, objects, and causal state changes; use when each timestamped beat must become one physically coherent illustrated moment whose identity, environment, camera grammar, and state continuity persist across independent image generations without educational cards, bullet layouts, or inherited presentation scaffolding.
---

# Genre module: cinematic-storyboard

## 0. What this module is for

This module converts timestamped narration into a sequence of full-bleed illustrated moments from one continuous visual world. The visual language stays stable while shot distance, light, local palette, and physical state change only when the source supports the change. The identity lock is the persisted reference sheet for every recurring person, creature, object, and location; a story without recurring identities uses the construction system and environment formula as its lock instead.

## 1. Genre grammar (module policy)

- Treat each assigned narration window as one concrete visual beat, event, relationship, state, or transition; make the source words visible through bodies, objects, space, light, and consequence.
- Use one full-bleed 16:9 world captured by one deliberate camera; keep foreground, middle distance, background, depth, and focal hierarchy physically coherent.
- Use an establishing frame for orientation, scale, geography, or system state; keep the relevant actors and environment readable.
- Use an interaction frame when meaning depends on multiple agents; stage eyelines, gestures, distance, and the shared object or event that connects them.
- Use a process-detail frame when the source explains making, repairing, measuring, transforming, or using; show the decisive hand, tool, material state, and immediate result.
- Use an emotion-close frame when reaction, realization, fear, resolve, or intimate detail carries the beat; let expression and posture carry the image without decorative text.
- Use an action-impact frame only when the source supplies force, danger, conflict, pursuit, or sudden consequence; imply motion through pose, direction, debris, light, and depth rather than spectacle.
- Use a restrained transition frame only when the narration changes place, time, or state; never use a fade, black hold, or export artifact as a style reference.
- Render confident dark contours, painted or cel-like value planes, controlled material texture, atmospheric depth, natural occlusion, and lighting motivated by the actual setting and time.
- Derive the local palette from setting, materials, weather, practical light, and emotional beat; keep the construction language stable without forcing one hue across the deck.
- Lock recurring identities and locations before slide compilation; later frames quote their persisted reference lines instead of re-describing them from local memory.
- Separate immutable identity facts from changing state facts. Thread wardrobe, damage, prop position, weather, time, light, and action consequences from one frame's ending state into the next frame's starting state.
- When the source describes a sequence, hierarchy, or transformation, encode order through physical staging, repeated states, gesture, or a world-native mark; do not replace a real object with a generic icon.
- Render diegetic words only when the narration calls for a readable sign, interface, label, or impact word; keep them sparse, exact, legible, and subordinate to the scene.
- Let the source determine people, objects, places, cultures, eras, and actions. The module supplies representation rules, never story inventory.

## 2. Negative rules

- Do not render cards, dashboard chrome, poster borders, pasted panels, split-screen layouts, title cards, bullet lists, gold keyword hierarchy, or educational scaffolding.
- Do not invent a character, location, era, object, prop, relationship, or action not supported by the assigned source window or an explicit carry-forward state.
- Do not make a recurring identity or location fresh from memory; use the persisted reference artifact and exact active reference lines.
- Do not freeze a changing state or change a stable state without a source-backed transition.
- Do not use a generic stock photograph, glossy 3D render, sterile vector diagram, random fantasy ornament, or generic science glyph in place of a source-specific physical thing.
- Do not use a fixed deck-wide palette, camera, location, or lighting preset when the source calls for a different local condition.
- Do not add a measurement, annotation, interface, label, watermark, logo, or brand mark unless the source and module policy authorize it.
- Do not put product branding or a watermark into the image-model request; branding is a later compositing operation.
- Do not use theatrical camera movement, impossible perspective, broken contact, or physically contradictory light to create excitement.
- Do not treat a beautiful but source-unsupported frame as a pass.

## 3. Style bible

Read reference.md verbatim into every frame request's ACTIVE REFERENCES / VERBATIM LOCKS field. It contains the environment formula, identity/location lock protocol, construction language, closed color vocabulary, narration-pattern devices, and composition defaults.

**Locked:**

- the line, value-plane, texture, depth, and lighting language;
- persisted identity-sheet and location-sheet facts for recurring entities;
- the identity/state separation and prior-frame state handoff;
- the source segment, timestamp window, evidence quotes, and chosen visual beat;
- the physical camera grammar, scale, contact, and causal relationships.

**Allowed to vary per frame:**

- shot family, camera distance, angle, direction, and focal placement when the beat supports it;
- local palette, weather, material, time, and practical light when source-backed;
- pose, expression, wardrobe condition, prop position, damage, and environmental state through the state ledger;
- background activity and texture only when they carry no unsupported story claim.

## 4. Pacing logic

- The host application's pacing contract is authoritative and is seeded into every Luna planning request: create one cinematic frame about every **5 seconds for every audio duration**.
- Every non-final frame must stay inside the host's allowed cadence window and the final tail may be shorter. The local validator rejects a frame that exceeds the cadence or drifts away from its assigned transcript window.
- The five-second cadence does not mean meaningless rapid cuts. Every frame must contain one source-backed visual beat, and every cut must stay at a real transcript/context boundary so the image still matches what the speaker is saying.
- Use establishing, interaction, detail, close, impact, and transition frames according to source function while honoring the host cadence; never hold one generic shot for a long span and pretend the timing rule is satisfied elsewhere.

## 5. Text policy

In-image text is allowed only when the narrated world contains a readable sign, interface, label, measurement, or impact word. Render only the exact supplied source-backed text through that diegetic object, once, at a readable scale. Do not add captions, subtitles, title cards, bullet stacks, decorative headings, explanatory panels, or product branding.

## 6. Branding — explicit exception

Any channel mascot, logo, or outro card is fixed brand identity, not per-episode generated content, and it is expected to break this module's own visual rules on purpose. Branding belongs to post-render compositing, never to the image-model context. If no compositing step exists, flag that as a pipeline gap for the team instead of prompting the image model to draw the brand asset.

## 7. Validators this module needs

- **Segment fidelity:** every depicted event, relationship, object, and state change must trace to exact words in the assigned timestamp window or an explicit prior-state carry-forward.
- **Identity-consistency check:** recurring people, creatures, vehicles, props, and objects must match their persisted reference sheets and active reference lines.
- **Environment-consistency check:** recurring locations must match the persisted location sheet, spatial anchors, lighting progression, and camera continuity.
- **State-ledger check:** each frame's starting state must equal the prior ending state, with only declared source-backed changes.
- **Provider-conditioning check:** verify whether the real image route accepted and used the attached reference artifacts; report text-only limits instead of implying equivalent conditioning.
- **Concept-and-causality check:** reject generic symbols, unsupported objects, impossible contact, broken scale, or light that contradicts the physical moment.
- **Text-and-annotation check:** reject any word or mark not authorized by the source and module policy, and reject vague or unlabeled measurements.
- **Pacing check:** flag long static holds and cuts that occur without a source-backed concept boundary.

## 8. What remains to wire in

The host integration contract is already active: the application discovers this folder by `MODULE.md`, uses the YAML `name` for selection labels, carries this file and every direct companion file into the session Luna/render context, and persists per-file plus bundle SHA-256 provenance. Future continuity improvements belong at the existing planning, reference-artifact, validation, or image-provider boundaries; do not replace the persisted locks with fresh per-slide descriptions.

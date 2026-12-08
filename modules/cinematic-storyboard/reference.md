# cinematic-storyboard style reference sheet

Read these lines back verbatim into every frame request's ACTIVE REFERENCES / VERBATIM LOCKS field — do not re-describe the style from paraphrase or memory.

## Full-bleed illustrated world (locked)

- Canvas: 1536x864 landscape, full bleed edge to edge, with no presentation border, card, dashboard, or pasted panel.
- Construction: cinematic graphic-novel frame with confident dark contours, painted or cel-like value planes, controlled material texture, atmospheric perspective, readable silhouettes, natural occlusion, and physically motivated light.
- The setting, subject, camera, foreground, middle distance, background, and light occupy one coherent world.
- Location geometry, recurring landmarks, practical light direction, time progression, and material behavior persist through the location reference record.
- Texture may vary only when it follows the source-backed material, weather, time, or light; texture must not invent a new event or object.

Reference prompt line:
> "Full-bleed cinematic graphic-novel world at 1536x864: confident dark contours, painted or cel-like value planes, controlled material texture, atmospheric depth, readable silhouettes, natural occlusion, one coherent camera, and physically motivated light with no presentation surface."

## Identity and environment construction (locked)

- Every recurring person, creature, vehicle, prop, and location receives a real persisted reference artifact before later frames reuse it.
- Identity facts are immutable: face or silhouette, body proportions, permanent markings, base wardrobe, canonical prop design, fixed landmarks, and stable material logic.
- State facts are threaded separately: pose, expression, wardrobe condition, carried prop, damage, weather, time, light, object position, and immediate consequence.
- Every frame declares its starting state and ending state; the next frame starts from the prior ending state.
- Active references quote the persisted sheet lines verbatim and name the sheet panels used; later prompts never recreate an identity or location from general knowledge.
- For a one-off generic subject, lock the construction and physical world formula for the frame without pretending it is a recurring named identity.

Reference prompt line:
> "Continuity lock: use the persisted identity and location artifacts verbatim; keep immutable identity facts unchanged, thread declared state facts from the prior ending state to the next starting state, and never re-invent a recurring entity or environment from memory."

## Color catalog (locked — closed set, extend deliberately)

| Color | Hex/value | Meaning | Use it when narration describes... |
|---|---|---|---|
| Ink contour | #151A24 | Structural linework, silhouette edge, and deep value anchor | The default contour and shadow separation in every scene. |
| Cool ambient blue | #567DA6 | Night, distance, cold air, water, or quiet atmospheric depth | The setting or practical conditions are cool, distant, nocturnal, or watery. |
| Warm practical amber | #D9955A | Firelight, lamps, dawn, dust-lit sun, or human warmth | A real local light source or warm material carries the beat. |
| Mist and highlight | #D6D9D0 | Fog, reflected light, pale sky, or edge separation | The scene needs atmospheric separation without adding a new object. |
| Impact red | #C44F4A | Danger, injury, alarm, heat, or a source-backed consequence | The narration explicitly supplies danger, injury, warning, or intense physical change. |
| Living green | #6E9B72 | Vegetation, organic material, terrain, and grounded life | The setting or object is defined by living or natural green material. |
| Mineral umber | #8B6A50 | Earth, stone, wood, rust, leather, and aged material | The scene's key material is grounded, mineral, wooden, or weathered. |

Do not add a new color on the strength of a single visual impulse. A new color earns a place only when a distinct recurring narration pattern needs it; local palette variation must remain physically and narratively motivated.

## Narration pattern → device mapping

This is the practical "create THIS kind of image when the transcript reads like THIS" guide. Match the pattern, don't copy an example — narration will vary in wording every time.

| Narration pattern | Device | Visual description |
|---|---|---|
| The narration establishes a new place, scale, or system state | Establishing frame | Show the geography, relevant actors, depth layers, and practical light that orient the viewer before the action begins. |
| Meaning depends on a conversation, confrontation, exchange, or shared task | Interaction frame | Stage eyelines, body distance, gestures, and the shared object or consequence that connects the agents. |
| The narration explains making, repairing, measuring, using, or transforming | Process-detail frame | Show the decisive hand, tool, material state, contact, and immediate result at a physically believable scale. |
| A reaction, realization, fear, resolve, or intimate detail carries the beat | Emotion-close frame | Use expression, posture, selective focus, and a meaningful surrounding detail; do not add decorative text. |
| The source supplies force, danger, pursuit, conflict, or sudden consequence | Action-impact frame | Use a source-backed pose, direction, debris, light, and overlapping depth to imply force without random spectacle. |
| The source changes place, time, weather, or state without a new action | Transition frame | Use a restrained environmental or spatial change that bridges the prior and next state while preserving continuity anchors. |
| The source names a measurable quantity or boundary | Diegetic measuring device | Attach the exact value to a real ruler, gauge, sign, boundary, or world-native marker; never use a vague unlabeled pointer. |

This table is a starting vocabulary, not an exhaustive list — new source material will surface new patterns. When adding one, preserve the same shape: narration pattern, device, and concrete visual description.

## Composition defaults

- Use one calm, deliberate camera and let shot distance, angle, direction, and focal placement change only when the source beat supports it.
- Build foreground, middle distance, and background only when the real setting supports those planes; use depth to clarify action, scale, and causality.
- Keep every substantial region of the canvas purposeful through source-relevant subject, action, light, texture, depth, or world-native annotation.
- Do not fill empty space with unrelated meteors, satellites, symbols, particles, or background activity.
- Preserve the location's camera-side geography across cuts; a new angle may change viewpoint but may not silently relocate the world.
- Reserve readable quiet space only for source-authorized diegetic text or required compositing-safe placement; never turn it into an educational panel.

## Explicitly out of scope for this sheet

Any channel mascot, logo, watermark, outro card, or recurring brand asset is not part of this style system. It is fixed identity, belongs to post-render compositing, and must never be requested from the image model as per-frame content.

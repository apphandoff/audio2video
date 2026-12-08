// Stable release fields; only their human-facing meaning varies by module.
export const VISUAL_REVIEW_CHECK_KEYS = Object.freeze([
  'language_and_copy',
  'template_layout',
  'concept_visuals',
  'annotations_and_safe_area',
  'readability_and_watermark',
]);

const SHARED_CHECKS = {
  language_and_copy: 'Any visible words match the narration and its language.',
  template_layout: 'Each frame follows the selected module’s composition and visual style.',
  concept_visuals: 'The visual clearly represents the idea or event in its narration window.',
  annotations_and_safe_area: 'Any symbols, annotations, or quantities are source-faithful and stay inside the safe area.',
  readability_and_watermark: 'Any text is readable and safely placed; there are no generated logos or watermarks.',
};

const MODULE_CHECKS = {
  education: {
    language_and_copy: 'Language and copy are correct; factual bullets are not written as questions.',
    template_layout: 'Each frame follows its selected Type 1, Type 2, or opening/closing layout.',
    concept_visuals: 'Illustrations, palette, and texture explain the concept without decorative filler.',
    annotations_and_safe_area: 'Any diagrams and annotations are meaningful, source-backed, and inside the safe area.',
  },
  'stick-figure': {
    language_and_copy: 'Any words or speech bubbles match the narration and its language; there are no titles or bullet lists.',
    template_layout: 'Each frame uses expressive hand-inked stick figures, textured paper, and purposeful composition.',
    concept_visuals: 'Expressions, poses, props, and any color wash clearly communicate the narrated idea.',
    annotations_and_safe_area: 'Figures and devices stay inside the safe area; any symbols, arrows, or values are source-backed.',
  },
  'cinematic-storyboard': {
    template_layout: 'Each frame is a cinematic illustration, without educational panels, bullet lists, or title cards.',
    concept_visuals: 'Characters, locations, and recurring props match their locked references and current story state.',
    annotations_and_safe_area: 'The action matches its narration window, with physical causality and safe framing preserved.',
  },
};

export function visualReviewChecklistFor(genre) {
  const labels = { ...SHARED_CHECKS, ...MODULE_CHECKS[genre] };
  return VISUAL_REVIEW_CHECK_KEYS.map((key) => [key, labels[key]]);
}

export function approvedReviewPayload(images, { confirmed, reviewer, notes, score = 100, frameEvidence = [] }) {
  if (confirmed !== true) throw new Error('Confirm that you reviewed and approve every image before compiling.');
  if (!images.length || images.some((image) => image.status !== 'complete' || !/^[a-f0-9]{64}$/.test(image.sha256 || ''))) {
    throw new Error('Every image must be committed before it can be approved.');
  }
  const checks = Object.fromEntries(VISUAL_REVIEW_CHECK_KEYS.map((key) => [key, true]));
  return {
    score,
    reviewer: reviewer.trim() || 'Local reviewer',
    notes: notes.trim() || 'The human reviewer approved every current image for compilation.',
    attestation: `I reviewed all ${images.length} committed images and accept this exact image set, including any noted variations, for video compilation.`,
    checks,
    frame_evidence: images.map((image) => {
      const prior = frameEvidence.find((frame) => frame.number === Number(image.number) && frame.image_sha256 === image.sha256);
      return {
        number: Number(image.number), image_sha256: image.sha256, checks: { ...checks },
        notes: prior?.notes?.trim() || `Human reviewer accepted this committed frame: ${image.topic}.`,
      };
    }),
  };
}

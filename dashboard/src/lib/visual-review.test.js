import test from 'node:test';
import assert from 'node:assert/strict';
import { VISUAL_REVIEW_CHECK_KEYS, approvedReviewPayload, visualReviewChecklistFor } from './visual-review.js';

test('stick-figure review checks its own drawing grammar, not educational slides', () => {
  const checks = Object.fromEntries(visualReviewChecklistFor('stick-figure'));
  assert.match(checks.template_layout, /expressive hand-inked stick figures.*textured paper/);
  assert.match(checks.concept_visuals, /Expressions, poses, props/);
  assert.doesNotMatch(Object.values(checks).join(' '), /Type 1|Type 2|bullets are not written as questions|required watermark/);
  assert.match(checks.language_and_copy, /no titles or bullet lists/);
});

test('education keeps its educational layout and factual-copy checks', () => {
  const checks = Object.fromEntries(visualReviewChecklistFor('education'));
  assert.match(checks.template_layout, /Type 1, Type 2/);
  assert.match(checks.language_and_copy, /factual bullets are not written as questions/);
});

test('cinematic review checks reference and story-state continuity', () => {
  const checks = Object.fromEntries(visualReviewChecklistFor('cinematic-storyboard'));
  assert.match(checks.concept_visuals, /locked references and current story state/);
  assert.doesNotMatch(Object.values(checks).join(' '), /Type 1|Type 2|required watermark/);
});

test('new modules receive neutral checks without education assumptions', () => {
  for (const genre of ['future-module', undefined]) {
    const checks = Object.fromEntries(visualReviewChecklistFor(genre));
    assert.match(checks.template_layout, /selected module/);
    assert.doesNotMatch(Object.values(checks).join(' '), /Type 1|Type 2|bullet|stick figures|locked references|required watermark/);
  }
});

test('every module retains the exact five backend approval keys', () => {
  for (const genre of ['education', 'stick-figure', 'cinematic-storyboard', 'future-module']) {
    assert.deepEqual(visualReviewChecklistFor(genre).map(([key]) => key), [...VISUAL_REVIEW_CHECK_KEYS]);
    assert.equal(visualReviewChecklistFor(genre).length, 5);
  }
});

test('explicit human approval binds every current image and retains noted variations', () => {
  const images = [
    { number: 1, topic: 'First beat', status: 'complete', sha256: 'a'.repeat(64) },
    { number: 29, topic: 'Delayed reply', status: 'complete', sha256: 'b'.repeat(64) },
  ];
  const approval = approvedReviewPayload(images, {
    confirmed: true, reviewer: 'admin', notes: 'All images reviewed and accepted.',
    frameEvidence: [{ number: 29, image_sha256: 'b'.repeat(64), notes: 'Clothed-figure variation accepted by the human reviewer.' }],
  });
  assert.equal(approval.reviewer, 'admin');
  assert.equal(approval.score, 100);
  assert.match(approval.attestation, /reviewed all 2.*exact image set/);
  assert.deepEqual(approval.frame_evidence.map((frame) => frame.image_sha256), images.map((image) => image.sha256));
  assert.match(approval.frame_evidence[1].notes, /variation accepted/);
  for (const frame of approval.frame_evidence) assert.ok(VISUAL_REVIEW_CHECK_KEYS.every((key) => frame.checks[key] === true));
});

test('approval cannot be implicit or cover uncommitted images', () => {
  const options = { reviewer: 'admin', notes: 'Accepted.' };
  const images = [{ number: 1, topic: 'Beat', status: 'complete', sha256: 'a'.repeat(64) }];
  assert.throws(() => approvedReviewPayload(images, options), /Confirm that you reviewed/);
  assert.throws(() => approvedReviewPayload([{ ...images[0], status: 'running' }], { ...options, confirmed: true }), /must be committed/);
  assert.throws(() => approvedReviewPayload([], { ...options, confirmed: true }), /must be committed/);
});

// Older reports store the model name at the start of the assessment.
export function formatPhotoAssessment(description) {
  return description?.replace(/^CLIP ViT-B\/32\b/, 'AI Classifier');
}

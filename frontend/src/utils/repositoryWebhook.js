// Leaving the secret blank lets the server generate it without exposing it to the browser.
export function linkPayload(form, secret, install, baseUrl) {
  const payload = { ...form }
  if (secret.trim()) payload.webhook_secret = secret.trim()
  if (install) payload.install_hook = { base_url: baseUrl.trim() }
  return payload
}

// Generate locally only when an administrator needs a value for manual setup.
export function generateWebhookSecret() {
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(32))
  return Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('')
}

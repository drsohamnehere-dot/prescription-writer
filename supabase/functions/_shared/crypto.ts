function decodeBase64(value: string): Uint8Array {
  const binary = atob(value);
  return Uint8Array.from(binary, (character) => character.charCodeAt(0));
}

function toHex(value: Uint8Array): string {
  return Array.from(value, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function envBytes(name: string): Uint8Array {
  const value = Deno.env.get(name);
  if (!value) throw new Error(`Missing server configuration: ${name}`);
  const bytes = decodeBase64(value);
  if (bytes.length !== 32) throw new Error(`${name} must decode to 32 bytes`);
  return bytes;
}

export function normalizePhone(value: string): string {
  const normalized = value.replace(/[\s().-]/g, "");
  if (!/^\+[1-9]\d{7,14}$/.test(normalized)) {
    throw new Error("Phone number must use international format, for example +919876543210");
  }
  return normalized;
}

export async function lookupDigest(value: string): Promise<Uint8Array> {
  const key = await crypto.subtle.importKey(
    "raw", envBytes("CONTACT_LOOKUP_KEY"), { name: "HMAC", hash: "SHA-256" }, false, ["sign"],
  );
  return new Uint8Array(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(value)));
}

export async function phoneLookupHex(phone: string): Promise<string> {
  return toHex(await lookupDigest(normalizePhone(phone)));
}

export async function encryptPhone(phoneValue: string): Promise<{ ciphertext: string; digest: string }> {
  const phone = normalizePhone(phoneValue);
  const key = await crypto.subtle.importKey(
    "raw", envBytes("CONTACT_ENCRYPTION_KEY"), "AES-GCM", false, ["encrypt"],
  );
  const nonce = crypto.getRandomValues(new Uint8Array(12));
  const sealed = new Uint8Array(await crypto.subtle.encrypt(
    { name: "AES-GCM", iv: nonce }, key, new TextEncoder().encode(phone),
  ));
  const combined = new Uint8Array(nonce.length + sealed.length);
  combined.set(nonce);
  combined.set(sealed, nonce.length);
  return { ciphertext: `\\x${toHex(combined)}`, digest: `\\x${toHex(await lookupDigest(phone))}` };
}

export async function decryptPhone(ciphertext: string): Promise<string> {
  const value = ciphertext.startsWith("\\x") ? ciphertext.slice(2) : ciphertext;
  const bytes = Uint8Array.from(value.match(/.{1,2}/g) ?? [], (part) => parseInt(part, 16));
  if (bytes.length < 29) throw new Error("Invalid stored contact value");
  const key = await crypto.subtle.importKey(
    "raw", envBytes("CONTACT_ENCRYPTION_KEY"), "AES-GCM", false, ["decrypt"],
  );
  const clear = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: bytes.slice(0, 12) }, key, bytes.slice(12),
  );
  return new TextDecoder().decode(clear);
}

export async function sameDigest(left: string, right: Uint8Array): Promise<boolean> {
  const leftBytes = left.startsWith("\\x")
    ? Uint8Array.from(left.slice(2).match(/.{1,2}/g) ?? [], (part) => parseInt(part, 16))
    : new Uint8Array();
  if (leftBytes.length !== right.length) return false;
  let diff = 0;
  for (let i = 0; i < leftBytes.length; i++) diff |= leftBytes[i] ^ right[i];
  return diff === 0;
}

export async function rateBucketHash(value: string): Promise<string> {
  const keyValue = Deno.env.get("RATE_LIMIT_HMAC_KEY");
  if (!keyValue) throw new Error("Missing server configuration: RATE_LIMIT_HMAC_KEY");
  const key = await crypto.subtle.importKey(
    "raw", decodeBase64(keyValue), { name: "HMAC", hash: "SHA-256" }, false, ["sign"],
  );
  const digest = new Uint8Array(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(value)));
  return `\\x${toHex(digest)}`;
}

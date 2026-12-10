// FR-022 / A-14 (MET-21): pure helpers of the profile form. No React, so `node --test` can import them.

export type Contact = { contactEmail: string; phone: string };

// The same rules as the API (accounts ProfileUpdateRequestSerializer), checked before sending.
export function contactErrors(draft: Contact): ("profileEmailInvalid" | "profilePhoneInvalid")[] {
  const errors: ("profileEmailInvalid" | "profilePhoneInvalid")[] = [];
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(draft.contactEmail.trim()) || draft.contactEmail.trim().length > 254) errors.push("profileEmailInvalid");
  if (!/^[0-9 +().-]{0,32}$/.test(draft.phone.trim())) errors.push("profilePhoneInvalid");
  return errors;
}

// Only the editable fields that changed are sent; identity fields are never part of the request (A-14).
export function contactChanges(saved: Contact, draft: Contact): Partial<Contact> {
  const changes: Partial<Contact> = {};
  if (draft.contactEmail.trim() !== saved.contactEmail) changes.contactEmail = draft.contactEmail.trim();
  if (draft.phone.trim() !== saved.phone) changes.phone = draft.phone.trim();
  return changes;
}

// Data only. Skill paths and free-form instructions never come from role assignments.
export const ROLES = ["orchestrate", "discussion", "worker", "monitor", "writing", "memory-maintainer", "everything"] as const;

export const rolesField = {
  type: "array", items: { type: "string", enum: ROLES }, uniqueItems: true,
  description: "Persistent roles. Supply the complete replacement list, [] to clear, omit to keep. Use orchestrate for a project lead. Roles do not change the model or grant permissions.",
};

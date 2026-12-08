// Public client configuration for Cyno Cloud Control (safe for static hosting: RLS enforces all permissions).
window.CYNO_CLOUD_CONFIG = {
  supabaseUrl: "https://trysldvyygyjxklrlona.supabase.co",
  supabasePublishableKey: "sb_publishable_n1B9BoikzDJkRJgwiJ6w9A_HkvFNjlh",
  defaultRobotId: "iit-main",
  // Quota-saver default: pauses live Realtime telemetry streams & 15s watch heartbeats;
  // Knowledge Base edits, media uploads, and manual sync stay 100% active.
  autoLiveSync: false,
};

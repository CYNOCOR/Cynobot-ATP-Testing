import "jsr:@supabase/functions-js/edge-runtime.d.ts";
import { createClient } from "jsr:@supabase/supabase-js@2";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type, x-robot-id, x-robot-token, x-media-kind, x-media-name",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: corsHeaders });
  }
  if (req.method !== "POST") {
    return new Response(JSON.stringify({ error: "Method not allowed" }), {
      status: 405,
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }

  const robotId = (req.headers.get("x-robot-id") || "").trim().toLowerCase();
  const robotToken = (req.headers.get("x-robot-token") || "").trim();
  const kind = req.headers.get("x-media-kind") === "puzzle" ? "puzzle" : "card";
  const rawName = (req.headers.get("x-media-name") || "").trim();
  const safeName = rawName.replace(/[^a-zA-Z0-9._-]/g, "-");

  if (!robotId || !robotToken || !safeName) {
    return new Response(JSON.stringify({ error: "Missing robot headers or file name" }), {
      status: 400,
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }

  const supabaseUrl = Deno.env.get("SUPABASE_URL")!;
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
  const admin = createClient(supabaseUrl, serviceKey, { auth: { persistSession: false } });

  const { data: valid, error: authErr } = await admin.rpc("verify_robot_token", {
    p_robot_id: robotId,
    p_token: robotToken,
  });
  if (authErr || valid !== true) {
    return new Response(JSON.stringify({ error: "Invalid robot token" }), {
      status: 401,
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }

  const bytes = new Uint8Array(await req.arrayBuffer());
  if (bytes.byteLength === 0 || bytes.byteLength > 12 * 1024 * 1024) {
    return new Response(JSON.stringify({ error: "File must be between 1 B and 12 MB" }), {
      status: 400,
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }

  const contentType = req.headers.get("content-type") || "application/octet-stream";
  const folder = kind === "puzzle" ? "puzzles" : "cards";
  const storagePath = `${robotId}/${folder}/${safeName}`;
  const hash = await sha256Hex(bytes);

  const { error: upErr } = await admin.storage.from("cyno-media").upload(storagePath, bytes, {
    contentType,
    upsert: true,
  });
  if (upErr) {
    return new Response(JSON.stringify({ error: upErr.message }), {
      status: 500,
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }

  await admin.from("robot_media").upsert({
    robot_id: robotId,
    kind,
    name: safeName,
    storage_path: storagePath,
    sha256: hash,
    size_bytes: bytes.byteLength,
    updated_at: new Date().toISOString(),
  });

  return new Response(
    JSON.stringify({ ok: true, storage_path: storagePath, sha256: hash, size_bytes: bytes.byteLength }),
    { headers: { ...corsHeaders, "Content-Type": "application/json" } },
  );
});

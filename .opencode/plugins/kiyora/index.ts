import { Plugin } from "@opencode/plugin"

// These tools are the only way Kira touches the host stack. Each one is a
// typed call to Kiyora's own API; the model never gets a command string or a
// path. The token in the environment is issued per chat turn and revoked when
// the process exits, so a call cannot outlive its conversation.

const actionUrl = () =>
  process.env.KIYORA_CHAT_ACTION_URL || "http://127.0.0.1:7860/api/chat/action"
const actionToken = () => process.env.KIYORA_CHAT_ACTION_TOKEN || ""

async function act(payload: Record<string, unknown>): Promise<string> {
  const token = actionToken()
  if (!token) {
    return "Kiyora actions are unavailable in this session (no action token)."
  }
  try {
    const response = await fetch(actionUrl(), {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-kiyora-chat-token": token,
      },
      body: JSON.stringify(payload),
    })
    const text = await response.text()
    return response.ok
      ? text
      : `Action failed (${response.status}): ${text}`
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    return `Action failed: ${message}`
  }
}

type AgentToolSpec = {
  name: string
  description: string
  input_schema: Record<string, unknown>
}

// Studio and generation tools are defined once in Kiyora (app/agent_tools.py,
// shared with `kiyora mcp`); the server lists them for this turn's token.
async function agentTools(): Promise<AgentToolSpec[]> {
  try {
    const response = await fetch(`${actionUrl()}/tools`, {
      headers: { "x-kiyora-chat-token": actionToken() },
    })
    if (!response.ok) return []
    const body = (await response.json()) as { tools?: AgentToolSpec[] }
    return body.tools ?? []
  } catch {
    return []
  }
}

const serviceSchema = {
  type: "object",
  properties: {
    service: {
      type: "string",
      enum: ["comfy", "llm", "all"],
      description: "Which service: comfy (ComfyUI), llm, or all.",
    },
  },
  additionalProperties: false,
}

export default Plugin.define({
  id: "kiyora-actions",
  async setup(ctx) {
    if (!actionToken()) {
      // The terminal `kiyora ask` path has no token; do not advertise tools that
      // would only return an authentication error.
      return
    }
    const studioTools = await agentTools()
    await ctx.tool.transform((editor) => {
      for (const spec of studioTools) {
        editor.add({
          name: spec.name,
          description: spec.description,
          input: spec.input_schema,
          options: { codemode: false },
          execute: async (input: Record<string, unknown>) => ({
            content: await act({ op: spec.name, args: input }),
          }),
        })
      }

      editor.add({
        name: "kiyora_status",
        description:
          "Current ComfyUI, LLM and Kiyora readiness, including the probe error for a failed service. Read-only.",
        input: { type: "object", properties: {}, additionalProperties: false },
        options: { codemode: false },
        execute: async () => ({ content: await act({ op: "status" }) }),
      })

      editor.add({
        name: "kiyora_doctor",
        description:
          "Host and stack diagnostics: GPU, VRAM, RAM, model disk, free space, ComfyUI queue and permitted error artifacts. Raw service logs are operator-only. Read-only.",
        input: { type: "object", properties: {}, additionalProperties: false },
        options: { codemode: false },
        execute: async () => ({ content: await act({ op: "doctor" }) }),
      })

      editor.add({
        name: "kiyora_logs",
        description:
          "Check whether a service log action is available. Raw service logs are operator-only.",
        input: {
          type: "object",
          properties: {
            service: {
              type: "string",
              enum: ["comfy", "llm"],
              description: "Which service log to read.",
            },
            lines: {
              type: "number",
              description: "How many trailing lines (default 80, max 400).",
            },
          },
          required: ["service"],
          additionalProperties: false,
        },
        options: { codemode: false },
        execute: async (input: { service: string; lines?: number }) => ({
          content: await act({
            op: "logs",
            service: input.service,
            lines: input.lines ?? 80,
          }),
        }),
      })

      editor.add({
        name: "kiyora_start",
        description:
          "Start ComfyUI and/or the prompt LLM through Kiyora. When the model disk is detached this re-attaches it first, waits for health, and returns the new state. Use this instead of running `kiyora start`; the CLI cannot write its PID files inside the sandbox.",
        input: serviceSchema,
        options: { codemode: false },
        execute: async (input: { service?: string }) => ({
          content: await act({ op: "start", service: input.service ?? "all" }),
        }),
      })

      editor.add({
        name: "kiyora_free",
        description:
          "Unload ComfyUI's cached models and empty its CUDA cache. Refuses while a job is queued or running.",
        input: { type: "object", properties: {}, additionalProperties: false },
        options: { codemode: false },
        execute: async () => ({ content: await act({ op: "free" }) }),
      })

      editor.add({
        name: "kiyora_retry",
        description:
          "Queue a failed Kiyora job again, using the same profile, prompt and inputs. Returns the new job.",
        input: {
          type: "object",
          properties: {
            job_id: {
              type: "string",
              description: "The id of the failed job to retry.",
            },
          },
          required: ["job_id"],
          additionalProperties: false,
        },
        options: { codemode: false },
        execute: async (input: { job_id: string }) => ({
          content: await act({ op: "retry", job_id: input.job_id }),
        }),
      })
    })
  },
})

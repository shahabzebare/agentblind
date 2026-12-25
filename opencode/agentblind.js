// AgentBlind plugin for OpenCode 1.x and 2.x.
//
// scripts/install.py puts a one-line file in OpenCode's plugins folder that loads this one.
// It adds the MCP server and runs hooks/guard.py (through run-guard.sh) to:
//   - take a pasted key out of a message before it is saved or sent, and store it;
//   - stop commands and file reads that would show a secret;
//   - hide stored secrets in tool results, and in everything else a model request holds.
// No dependencies. Handles text that may contain secrets, so it never logs any of it.

import { spawn } from "node:child_process"
import { statSync } from "node:fs"
import { homedir } from "node:os"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

const ROOT = dirname(dirname(fileURLToPath(import.meta.url)))
const GUARD = join(ROOT, "hooks", "run-guard.sh")
const SERVER = [join(ROOT, "server", "run-server"), "serve"]
const TIMEOUT = { "opencode-pre": 15_000, "opencode-post": 90_000, "opencode-prompt": 90_000 }
const MIN_LENGTH = 8 // shorter values have no fingerprint (MIN_REDACT_LEN in agentblind_common.py)

/** Run the guard. Throws, without quoting any text, when it gives no usable answer. */
function guard(mode, input) {
  return new Promise((resolve, reject) => {
    const failed = (why) =>
      reject(new Error(`AgentBlind's guard did not run (${why}), so AgentBlind stopped this to be safe. Try again.`))
    const child = spawn("sh", [GUARD, mode], { stdio: ["pipe", "pipe", "ignore"] })
    const timer = setTimeout(() => {
      child.kill("SIGKILL")
      failed("timed out")
    }, TIMEOUT[mode])
    const out = []
    child.on("error", () => {
      clearTimeout(timer)
      failed("could not start")
    })
    child.stdin.on("error", () => {})
    child.stdout.on("data", (chunk) => out.push(chunk))
    child.on("close", (code) => {
      clearTimeout(timer)
      if (code !== 0) return failed(`exit code ${code}`)
      let answer
      try {
        answer = JSON.parse(Buffer.concat(out).toString("utf8"))
      } catch {
        return failed("unreadable answer")
      }
      if (answer.block) return reject(new Error(answer.block))
      resolve(answer)
    })
    child.stdin.end(JSON.stringify(input))
  })
}

async function checkTexts(mode, texts) {
  const answer = await guard(mode, { texts })
  if (answer.texts === undefined) return { texts, warning: answer.warning }
  if (!Array.isArray(answer.texts) || answer.texts.length !== texts.length)
    throw new Error("AgentBlind's guard gave an unusable answer, so AgentBlind stopped this to be safe. Try again.")
  return { texts: answer.texts, warning: answer.warning }
}

// ------------------------------------------------------------ hiding stored secrets
// Every model request carries the whole conversation, so remember what was checked. The
// index changes when a secret is added, so start over then.
const checked = new Map()
let checkedFor

function indexStamp() {
  try {
    const home = process.env.AGENTBLIND_HOME || join(homedir(), ".agentblind")
    return statSync(join(home.replace(/^~(?=$|\/)/, homedir()), "index.json")).mtimeMs
  } catch {
    return 0
  }
}

const isText = (x) => typeof x === "string" && x.length >= MIN_LENGTH && !/^data:[^,]{0,200};base64,/.test(x)
// Base64 images and other media: not text a fingerprint could match.
const isMedia = (x, key) => key === "data" && typeof (x.mediaType ?? x.mimeType ?? x.mime) === "string"

function collect(x, found, seen = new Set()) {
  if (isText(x)) found.add(x)
  else if (x && typeof x === "object" && !seen.has(x)) {
    seen.add(x)
    for (const [key, value] of Object.entries(x)) if (!isMedia(x, key)) collect(value, found, seen)
  }
}

function unfrozenCopy(x) {
  const fields = Object.getOwnPropertyDescriptors(x)
  for (const field of Object.values(fields)) field.configurable = true
  return Object.create(Object.getPrototypeOf(x), fields)
}

/** The same value with hidden text swapped in; unchanged parts keep their identity. */
function swap(x, seen = new Map()) {
  if (typeof x === "string") return checked.get(x) ?? x
  if (!x || typeof x !== "object") return x
  if (seen.has(x)) return seen.get(x)
  seen.set(x, x)
  let copy
  for (const [key, value] of Object.entries(x)) {
    if (isMedia(x, key)) continue
    const next = swap(value, seen)
    if (next === value) continue
    copy ??= Array.isArray(x) ? [...x] : unfrozenCopy(x)
    Object.defineProperty(copy, key, { value: next, enumerable: true, writable: true, configurable: true })
  }
  if (copy) seen.set(x, copy)
  return copy ?? x
}

async function hide(x) {
  const stamp = indexStamp()
  if (stamp !== checkedFor || checked.size > 50_000) {
    checked.clear()
    checkedFor = stamp
  }
  const found = new Set()
  collect(x, found)
  const texts = [...found].filter((text) => !checked.has(text))
  if (texts.length) {
    const answer = await checkTexts("opencode-post", texts)
    texts.forEach((text, i) => checked.set(text, answer.texts[i]))
  }
  return swap(x)
}

/** Hide stored secrets in some fields of an object OpenCode will go on using. */
async function hideIn(target, keys) {
  for (const key of keys) {
    if (target[key] === undefined) continue
    const next = await hide(target[key])
    if (next !== target[key]) target[key] = next
  }
}

async function hideInList(list) {
  const next = await hide(list)
  if (next !== list)
    next.forEach((item, i) => {
      if (item !== list[i]) list[i] = item
    })
}

// ------------------------------------------------------------ the other guards
async function checkTool(tool, args, cwd) {
  const answer = await guard("opencode-pre", { tool, args, cwd })
  if (answer.deny) throw new Error(answer.deny)
}

let warned = false

async function checkPrompt(texts) {
  if (!texts.length) return texts
  let answer
  try {
    answer = await checkTexts("opencode-prompt", texts)
  } catch (error) {
    // OpenCode shows a thrown error here only as "Unexpected server error", so say it in the
    // message instead, in place of the unchecked text.
    return texts.map(() => `[Message removed. ${error.message}]`)
  }
  if (!answer.warning || warned) return answer.texts
  warned = true
  return answer.texts.map((text, i) => (i ? text : `${text}\n\n[${answer.warning}]`))
}

// ------------------------------------------------------------ OpenCode 1.x
async function server({ directory }) {
  return {
    config: async (config) => {
      config.mcp ??= {}
      config.mcp.agentblind ??= { type: "local", command: SERVER, enabled: true, timeout: 120_000 }
    },
    "chat.message": async (_input, output) => {
      const parts = output.parts.filter((part) => part.type === "text" && typeof part.text === "string")
      const texts = await checkPrompt(parts.map((part) => part.text))
      parts.forEach((part, i) => {
        part.text = texts[i]
      })
    },
    "tool.execute.before": (input, output) => checkTool(input.tool, output.args, directory),
    "tool.execute.after": (_input, output) => hideIn(output, ["output", "title", "metadata", "content"]),
    "experimental.chat.messages.transform": (_input, output) => hideInList(output.messages),
  }
}

// ------------------------------------------------------------ OpenCode 2.x
async function setup(ctx) {
  if (!ctx.session?.hook || !ctx.tool?.hook) return // OpenCode 1.x calls setup() too
  await ctx.mcp.transform((servers) => {
    if (!servers.get("agentblind"))
      servers.set("agentblind", { type: "local", command: SERVER, timeout: { startup: 120_000 } })
  })
  await ctx.session.hook("prompt", async (event) => {
    const [text] = await checkPrompt([event.prompt.text])
    if (text !== event.prompt.text) event.prompt.text = text
  })
  await ctx.tool.hook("execute.before", (event) => checkTool(event.tool, event.input, ctx.location?.directory))
  await ctx.tool.hook("execute.after", async (event) => {
    if (event.status === "completed") await hideIn(event, ["result"])
  })
  for (const name of ["context", "compaction", "generate", "title"])
    await ctx.session.hook(name, (event) => hideInList(event.messages))
}

export default { id: "agentblind", server, setup }

// One x402 call to SwapHunt. Dry run by default; pass --pay (or X402_PAY=1) to pay.
// It pays only what it shows: the advertised price ($0.001), in USDC on Base, to SwapHunt's own address,
// and never twice for one call (the pending-payment journal below; same rules as ../python/x402_guard.py).
import { closeSync, existsSync, fsyncSync, openSync, readFileSync, renameSync, unlinkSync, writeFileSync } from "node:fs";
import { randomBytes } from "node:crypto";
import { fileURLToPath } from "node:url";
import { decodePaymentResponseHeader, wrapFetchWithPayment, x402Client } from "@x402/fetch";
import { ExactEvmScheme } from "@x402/evm";
import { createPublicClient, http, parseAbi } from "viem";
import { privateKeyToAccount } from "viem/accounts";
import { base } from "viem/chains";

const BASE = (process.env.SWAPHUNT_API_URL || "https://x402.swaphunt.dev").replace(/\/$/, ""); // override only for tests
const PATH = "/v1/market/fear-greed";
const PRICE = 1000n; // the advertised price in USDC atomic units ($0.001, docs/endpoints.md): never pay more
const PAY_TO_ALLOWLIST = new Set(["0xd6b585dd2f48263d08fb75ea28c1598d845d23a8"]); // SwapHunt; empty = pay no one
const BASE_MAINNET = "eip155:8453";
const USDC_ON_BASE = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913";
const PAY = process.argv.includes("--pay") || process.env.X402_PAY === "1";
const MAX_TIMEOUT_SECONDS = 300; // longest validity window signed; SwapHunt's own 402s ask for 300
const PENDING = process.env.X402_PENDING_FILE || fileURLToPath(new URL(".x402-pending.json", import.meta.url));
const KEY = `GET ${PATH}`; // what one call is: a retry of it must never pay twice

type Req = { scheme: string; network: string; asset: string; amount: string; payTo: string; maxTimeoutSeconds?: number;
  extra?: Record<string, unknown> };
const usd = (atomic: bigint | string | number) => `$${(Number(atomic) / 1e6).toFixed(3)}`;
const stop = (msg: string): never => { console.error(msg); process.exit(1); };

// Why a payment requirement may not be signed, or null if it may.
function refusal(r: Req): string | null {
  if (PAY_TO_ALLOWLIST.size === 0) return "the payTo allowlist is empty, so no address may be paid";
  if (r.scheme !== "exact" || r.network !== BASE_MAINNET || r.asset.toLowerCase() !== USDC_ON_BASE)
    return `only exact USDC on Base (${BASE_MAINNET}) is paid, not ${r.scheme} ${r.asset} on ${r.network}`;
  if (!PAY_TO_ALLOWLIST.has(r.payTo.toLowerCase())) return `payTo ${r.payTo} is not in the allowlist`;
  if (!/^\d+$/.test(r.amount) || BigInt(r.amount) > PRICE) return `${usd(r.amount)} is more than the advertised ${usd(PRICE)}`;
  const flow = r.extra?.paymentFlow;
  if (flow !== undefined && flow !== "authorization")
    return `paymentFlow "${flow}" settles before the data is sent; only "authorization" is paid`;
  const method = r.extra?.assetTransferMethod;
  if (method !== undefined && method !== "eip3009")
    return `assetTransferMethod "${method}" is not paid; only EIP-3009 authorizations are`;
  const t = r.maxTimeoutSeconds;
  if (typeof t !== "number" || !Number.isFinite(t) || t < 1 || t > MAX_TIMEOUT_SECONDS)
    return `maxTimeoutSeconds ${t} is outside 1..${MAX_TIMEOUT_SECONDS}`;
  return null;
}

// --- Pending-payment journal ---------------------------------------------------------------------
// Every signed authorization is written down before it is sent and removed once the API confirms it.
// One that stays behind has an unknown outcome: nothing new is signed until, after its validBefore has
// passed on Base, the USDC contract says whether its nonce was used (paid) or not (never can be).
type Entry = { id: string; key: string; pid: number; created: number; payment_id: string; nonce?: string;
  from?: string; valid_before?: number; amount?: number; pay_to?: string; signed?: number };
type State = { entries: Entry[]; payment_ids: Record<string, string> };

// Read, change and write the journal under an exclusive lock file. fn must not exit the process.
function journal<T>(fn: (s: State) => T): T {
  const lock = `${PENDING}.wxlock`; // exclusive across processes; holds the owner's pid
  for (let i = 0; ; i++) {
    try { const fd = openSync(lock, "wx"); writeFileSync(fd, String(process.pid)); closeSync(fd); break; } catch {
      let owner = 0;
      try { owner = Number(readFileSync(lock, "utf8")) || 0; } catch { continue; } // released meanwhile
      if (owner && !alive(owner)) { try { unlinkSync(lock); } catch {} continue; } // left by a crashed run
      if (i > 50) stop(`Not paid: the journal lock ${lock} is held by process ${owner}.`);
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 100);
    }
  }
  try {
    const state: State = { entries: [], payment_ids: {}, ...(existsSync(PENDING) ? JSON.parse(readFileSync(PENDING, "utf8")) : {}) };
    const result = fn(state);
    const fd = openSync(`${PENDING}.tmp`, "w");
    try { writeFileSync(fd, JSON.stringify(state, null, 1)); fsyncSync(fd); } finally { closeSync(fd); } // on disk first
    renameSync(`${PENDING}.tmp`, PENDING);
    return result;
  } finally { unlinkSync(lock); }
}

const alive = (pid: number) => { try { process.kill(pid, 0); return true; } catch (e: any) { return e.code === "EPERM"; } };
const when = (ts: number) => new Date(ts * 1000).toISOString().replace("T", " ").slice(0, 19) + " UTC";
const rpc = createPublicClient({ chain: base, transport: http(process.env.BASE_RPC_URL || "https://mainnet.base.org") });
const usdcAbi = parseAbi(["function authorizationState(address authorizer, bytes32 nonce) view returns (bool)"]);

// null while the authorization can still settle; otherwise whether it was used.
async function authorizationUsed(e: Entry): Promise<boolean | null> {
  if (Date.now() / 1000 <= e.valid_before!) return null;
  const block = await rpc.getBlock();
  if (block.timestamp <= BigInt(e.valid_before!)) return null;
  return rpc.readContract({ address: USDC_ON_BASE, abi: usdcAbi, functionName: "authorizationState",
    args: [e.from as `0x${string}`, e.nonce as `0x${string}`], blockNumber: block.number });
}

async function begin(): Promise<Entry> {
  const signed = journal((s) => s.entries.filter((e) => e.nonce));
  const outcomes = new Map<string, boolean>();
  for (const e of signed) {
    const what = `an earlier payment of ${usd(e.amount!)} for ${e.key}`;
    let used: boolean | null;
    try { used = await authorizationUsed(e); } catch (err: any) {
      return stop(`Not paid: ${what}: its outcome is unknown, and the Base RPC could not check it (${err?.name}). Set BASE_RPC_URL to a working Base RPC.`);
    }
    if (used === null)
      return stop(`Not paid: ${what}: its outcome is unknown, and it can still settle until ${when(e.valid_before!)}. Nothing new is signed before it is reconciled.`);
    outcomes.set(e.id, used);
  }
  const result = journal((s): Entry | string => {
    for (const e of [...s.entries]) {
      if (!e.nonce) {
        if (e.pid !== process.pid && alive(e.pid)) // a living process may still sign it: never dropped while it runs
          return `another process (pid ${e.pid}) is paying for ${e.key} right now; try again in a moment`;
        s.entries.splice(s.entries.indexOf(e), 1); // its process is gone, so it never signs anything
        continue;
      }
      if (!outcomes.has(e.id)) return "the journal changed while it was checked; try again";
      s.entries.splice(s.entries.indexOf(e), 1);
      const what = `an earlier payment of ${usd(e.amount!)} for ${e.key} (signed ${when(e.signed!)})`;
      if (outcomes.get(e.id)) {
        const note = `${what} was settled: it was paid, but its data was lost. See the wallet ${e.from} on basescan.org`;
        if (e.key === KEY) return `${note}. This run pays nothing, so a retry cannot pay twice`;
        console.log(note);
      } else {
        console.log(`${what} never settled: it was not paid and now never can be`);
        s.payment_ids[e.key] = e.payment_id;
      }
    }
    const entry: Entry = { id: randomBytes(8).toString("hex"), key: KEY, pid: process.pid, created: Date.now() / 1000,
      payment_id: s.payment_ids[KEY] ?? `swaphunt_${randomBytes(16).toString("hex")}` };
    delete s.payment_ids[KEY];
    s.entries.push(entry);
    return entry;
  });
  return typeof result === "string" ? stop(`Not paid: ${result}.`) : result;
}

// --- The call ----------------------------------------------------------------------------------------
// Unpaid request -> 402. The PAYMENT-REQUIRED header is base64 JSON with the price.
// Redirects are never followed, here or on the paid request: the payment goes only to the URL that was shown.
const header = (await fetch(BASE + PATH, { redirect: "manual" })).headers.get("PAYMENT-REQUIRED");
if (!header) stop(`Not paying: ${BASE + PATH} did not answer with a 402 and a PAYMENT-REQUIRED header.`);
const accepts: Req[] = JSON.parse(Buffer.from(header!, "base64").toString()).accepts;
const reasons = accepts.map(refusal);
const shown = accepts[reasons.indexOf(null)];
if (!shown) stop(`Not paying: ${reasons[0]}.`);
console.log(`Price: ${usd(shown.amount)} USDC on ${shown.network}, payTo ${shown.payTo}`);

if (!PAY) {
  console.log("Dry run: nothing paid. Re-run with --pay to pay.");
  process.exit(0);
}
if (!process.env.PRIVATE_KEY) stop("Set PRIVATE_KEY (a dedicated wallet with a few dollars of USDC on Base).");

const entry = await begin();
const key = process.env.PRIVATE_KEY!.replace(/^(0x)?/, "0x") as `0x${string}`; // accept keys with or without 0x
const client = new x402Client()
  .register(BASE_MAINNET, new ExactEvmScheme(privateKeyToAccount(key)))
  .setSpendControls({ maxAmountPerPayment: usd(PRICE) })
  // Sign only the terms that were shown: allowlisted payTo, USDC on Base, at most the advertised price.
  .registerPolicy((version: number, reqs: Req[]) => version !== 2 ? [] : reqs.filter((r) => refusal(r) === null
    && r.amount === shown.amount && r.payTo.toLowerCase() === shown.payTo.toLowerCase()));
client.registerExtension({ // payment-identifier: the same id for every attempt at this call, if the API declares it
  key: "payment-identifier",
  enrichPaymentPayload: async (payload: any, required: any) => {
    const declared = required.extensions?.["payment-identifier"];
    if (!declared || typeof declared !== "object") return payload;
    return { ...payload, extensions: { ...payload.extensions,
      "payment-identifier": { ...declared, info: { ...declared.info, id: entry.payment_id } } } };
  },
});
client.onAfterPaymentCreation(async ({ paymentPayload }: any) => { // written down before it is sent
  const auth = paymentPayload.payload.authorization;
  journal((s) => {
    const mine = s.entries.find((e) => e.id === entry.id);
    if (!mine || mine.nonce) throw new Error("refusing to sign a second authorization for the same call");
    Object.assign(mine, { nonce: auth.nonce, from: auth.from, valid_before: Number(auth.validBefore),
      amount: Number(auth.value), pay_to: auth.to, signed: Date.now() / 1000 });
  });
});

let res: Response | undefined, error: unknown;
const noRedirects = (input: RequestInfo | URL, init?: RequestInit) => fetch(input, { ...init, redirect: "manual" });
try { res = await wrapFetchWithPayment(noRedirects, client)(BASE + PATH); } catch (e) { error = e; }
const receipt = res?.headers.get("PAYMENT-RESPONSE");
const settled = res?.status === 200 && !!receipt && decodePaymentResponseHeader(receipt).success;
const unresolved = journal((s) => {
  const mine = s.entries.find((e) => e.id === entry.id);
  if (mine && (settled || !mine.nonce)) s.entries.splice(s.entries.indexOf(mine), 1);
  return !settled && !!mine?.nonce;
});
if (unresolved)
  stop(`Possibly paid, no data: the outcome is unknown. Nothing new will be signed until it is reconciled (automatically, once the authorization has expired). Journal: ${PENDING}`);
if (!settled) stop(`Not paid: ${error ? String(error) : `HTTP ${res?.status}`}`);
console.log(res!.status, await res!.json());
console.log(`This run cost ${usd(shown.amount)} (tx https://basescan.org/tx/${decodePaymentResponseHeader(receipt!).transaction})`);

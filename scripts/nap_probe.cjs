// Read only the trial account's own process health. Return no addresses or messages.
const fs = require("node:fs")
const read = p => fs.readFileSync(p,"utf8")
const account = process.argv[2]
if (!/^\d{5,12}$/.test(account)) throw Error("invalid account")
const root = "/app/.napuketto/"+account
const runtime = JSON.parse(read(root+"/runtime.json"))
if (String(runtime.uin)!==account || !Number.isInteger(runtime.selfHostPid)) throw Error("account mismatch")
const dir = "/proc/"+runtime.selfHostPid+"/fd"
const owned = new Set()
for (const fd of fs.readdirSync(dir)) {
  try {
    const m = fs.readlinkSync(dir+"/"+fd).match(/^socket:\[(\d+)\]$/)
    if(m) owned.add(m[1])
  } catch {}
}
let external=0
for(const table of ["tcp","tcp6"]) {
  for(const line of read("/proc/net/"+table).trim().split("\n").slice(1)) {
    const fields=line.trim().split(/\s+/)
    if(!owned.has(fields[9]) || fields[3]!=="01") continue
    const addr=fields[2].split(":")[0]
    if(!/^(?:[A-F0-9]{6}7F|0{24}01000000|0{16}FFFF0000[A-F0-9]{6}7F)$/.test(addr)) external++
  }
}
let login=0,last=0,logout=0,sync=0,lastPrivate=0,lastGroup=0
const lines=require("node:readline").createInterface({input:fs.createReadStream(root+"/napuketto-boot.log")})
lines.on("line",s=>{
  const ts=Date.parse(s.slice(1,25))/1000
  if(!Number.isFinite(ts))return
  const message=s.slice(27)
  if(message.startsWith("bootstrap: 登录成功 uin="+account)) { login=ts; last=0;sync=0 }
  if(/^接收 <- (群聊|私聊)/.test(message)){
    if(message.startsWith('接收 <- 私聊'))lastPrivate=ts
    else lastGroup=ts
    last=ts
    if(login && ts-login<5)sync++
  }
  if(/^(?:bootstrap: |kernel: )?(?:登录失败|掉线|被踢下线|登录失效|退出登录)/.test(message))logout=ts
})
lines.on("close",()=>console.log(JSON.stringify({external,login,last,logout,sync,lastPrivate,lastGroup})))

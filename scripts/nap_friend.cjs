// Only the fixed test acknowledgement can leave the container.
const fs = require('node:fs')
const answer = '【客服收发测试】已收到你的测试口令，小号自动回复成功。本次测试结束。'

async function check(action, grant, owner, request, now) {
  const {account,peer,code,start,until} = grant
  if (owner!==account || peer===owner || typeof peer!=='string' || !/^[1-9]\d{4,11}$/.test(peer) ||
      !/^[A-Z]{6}$/.test(code) || !Number.isSafeInteger(start) || !Number.isSafeInteger(until) ||
      until-start>1800 || now<start || now>=until || !['verify','ack'].includes(action)) throw Error('scope')
  if (String((await request('get_login_info',{})).user_id)!==account) throw Error('account')
  const list = await request('get_friend_list',{})
  if (!list.some(f=>!f.bot && !f.is_bot && String(f.user_id)===peer)) throw Error('not_friend')
  if (action==='verify') return 'verified'
  if (Date.now()/1000>=until) throw Error('expired')
  const lock='/run/nap-study/ack-'+code
  fs.writeFileSync(lock,'claimed',{flag:'wx',mode:0o600})
  const res=await request('send_private_msg',{user_id:Number(peer),message:[{type:'text',data:{text:answer}}]})
  if(!res || !/^-?[1-9]\d*$/.test(String(res.message_id))) throw Error('unknown')
  return 'acknowledged'
}

async function main() {
  const cfg=fs.readFileSync('/run/nap-study/napuketto.toml','utf8')
  const owner=cfg.match(/^qq = "(\d+)"/m)[1]
  const token=cfg.match(/^token = "([a-f0-9]{64})"/m)[1]
  const grant=JSON.parse(fs.readFileSync('/friend-test/grant.json','utf8'))
  if(process.argv[2]==='ack' && (grant.code!==process.argv[3] ||
      !/^[A-Z]{6}$/.test(grant.code) ||
      fs.readFileSync('/friend-test/'+grant.code+'.result','utf8')!=='claimed')) throw Error('scope')
  async function request(action,params) {
    const res=await fetch('http://127.0.0.1:18376/',{
      method:'POST',redirect:'error',signal:AbortSignal.timeout(6000),
      headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
      body:JSON.stringify({action,params})
    })
    if(!res.ok) throw Error('http_'+res.status)
    const reply=await res.json()
    if(reply.retcode!==0 || reply.status!=='ok') throw Error('api_'+Number(reply.retcode))
    return reply.data
  }
  console.log(await check(process.argv[2],grant,owner,request,Math.floor(Date.now()/1000)))
}
module.exports={check}
if(require.main===module) main().catch(e=>{
  console.log(/^(scope|account|not_friend|expired|http_\d+|api_-?\d+)$/.test(e.message)?e.message:'unknown')
  process.exitCode=1
})

// One-shot local config and a fixed, read-only query client. No public listener.
const fs = require('node:fs')
const dir = '/run/nap-study'
const path = dir + '/napuketto.toml'
const source = '/app/napuketto.toml'
const port = 18376
const allow = new Set(['get_login_info','get_group_list','get_friend_list',
  'get_group_msg_history','get_friend_msg_history'])

function initLocks() {
  const locks=dir+'/friend-locks'
  fs.mkdirSync(locks,{mode:0o700})
  fs.chownSync(locks,1000,1000)
}

function init() {
  const base = fs.readFileSync(source,'utf8')
  if(!/^httpServers = \[\]\r?$/m.test(base)) throw Error('expected empty HTTP list')
  const key = require('node:crypto').randomBytes(32).toString('hex')
  const config = base.replace(/^httpServers = \[\]\r?$/m,'')+
    '\n[[accounts.onebot11.httpServers]]\nenabled = true\nhost = "127.0.0.1"\nport = '+port+'\ntoken = "'+key+'"\n'
  fs.writeFileSync(path,config,{mode:0o600,flag:'wx'})
  fs.chownSync(path,1000,1000)
  initLocks()
}

function parameters(action,peer,cursor) {
  if (!allow.has(action)) throw Error('unsupported')
  if (!action.endsWith('_history')) return {}
  if (!/^[1-9]\d{4,11}$/.test(peer) || !/^-?\d{1,21}$/.test(cursor)) throw Error('invalid')
  return {[action==='get_group_msg_history'?'group_id':'user_id']:Number(peer),
    count:100,...(String(cursor)==='0'?{}:{message_seq:String(cursor)})}
}
async function read() {
  const config = fs.readFileSync(path,'utf8')
  const key = config.match(/^token = "([a-f0-9]{64})"/m)[1]
  const owner = config.match(/^qq = "(\d+)"/m)[1]
  async function request(action,params) {
    const res = await fetch('http://127.0.0.1:'+port+'/',{
      method:'POST',redirect:'error',signal:AbortSignal.timeout(30000),
      headers:{Authorization:'Bearer '+key,'Content-Type':'application/json'},
      body:JSON.stringify({action,params})
    })
    if(!res.ok) throw Error('http_'+res.status)
    const reply = await res.json()
    if(action.endsWith('_history') && reply.retcode===102 &&
       /^消息 -?\d+ 不存在$/.test(reply.message)) return {messages:[]}
    if(reply.retcode!==0 || reply.status!=='ok') throw Error('api_'+Number(reply.retcode))
    return reply.data
  }
  const lines=require('node:readline').createInterface({input:process.stdin})
  for await (const line of lines) {
    try {
      const {action,peer,cursor='0'}=JSON.parse(line)
      const params=parameters(action,peer,cursor)
      if (String((await request('get_login_info',{})).user_id)!==owner) throw Error('wrong_account')
      let data=true
      if(action!=='get_login_info') {
        const result=await request(action,params)
        if(action.endsWith('_list')) {
          data=result.filter(r=>!r.bot && !r.is_bot).map(r=>String(action==='get_group_list'?r.group_id:r.user_id))
        } else {
          data=result.messages.map(r=>{
            const {user_id,group_id,message_id,message_seq,time,message_type}=r
            const message=Array.isArray(r.message)?r.message.filter(s=>['text','reply','at'].includes(s.type))
              .map(s=>({type:s.type,data:{text:s.data?.text,id:s.data?.id,qq:s.data?.qq}})):[]
            return {user_id,group_id,message_id,message_seq,time,message_type,message,
              sender:{user_id:r.sender?.user_id,bot:r.sender?.bot,role:r.sender?.role}}
          })
        }
      }
      console.log(JSON.stringify({data}))
    } catch(e) {
      console.log(JSON.stringify({error:/^(?:api_-?\d+|http_\d+|wrong_account|unsupported)$/.test(e.message)?e.message:'query_failed'}))
    }
  }
}
module.exports={parameters,initLocks}
if(require.main===module){
  if(process.argv[2]==='init') init()
  else if(process.argv[2]==='read') read().catch(()=>{process.exitCode=1})
  else process.exitCode=2
}

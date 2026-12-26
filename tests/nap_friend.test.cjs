const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const {check} = require('../scripts/nap_friend.cjs')

test('only one fixed acknowledgement to the verified friend', async t=>{
  const now=Math.floor(Date.now()/1000)
  const grant={account:'100001',peer:'200002',code:'ABCDEF',start:now-2,until:now+60}
  let attempts=0, locked=false
  t.mock.method(fs,'writeFileSync',(file,value,opts)=>{
    assert.equal(opts.flag,'wx')
    if(locked)throw Error('claimed')
    locked=true
  })
  async function mock(action,params){
    if(action==='get_login_info')return {user_id:100001}
    if(action==='get_friend_list')return [{user_id:200002}]
    assert.equal(action,'send_private_msg')
    assert.equal(params.user_id,200002)
    assert.equal(params.message.length,1)
    assert.equal(params.message[0].type,'text')
    assert.match(params.message[0].data.text,/客服收发测试/)
    attempts++
    return {message_id:1212}
  }
  await assert.rejects(check('ack',grant,'300003',mock,now))
  await assert.rejects(check('ack',{...grant,peer:'400004'},grant.account,mock,now))
  await assert.rejects(check('ack',grant,grant.account,mock,now+100))
  await assert.rejects(check('send_group_msg',grant,grant.account,mock,now))
  assert.equal(await check('verify',grant,grant.account,mock,now),'verified')
  assert.equal(attempts,0)
  assert.equal(await check('ack',grant,grant.account,mock,now),'acknowledged:1212')
  await assert.rejects(check('ack',grant,grant.account,mock,now))
  assert.equal(attempts,1)
})

test('permission failure occurs before sending, missing receipt never means success',async t=>{
  const now=Math.floor(Date.now()/1000)
  const grant={account:'100001',peer:'200002',code:'ABCDEF',start:now-1,until:now+60}
  let blocked=true, sends=0
  t.mock.method(fs,'writeFileSync',file=>{
    assert.match(file,/friend-locks\/ack-ABCDEF$/)
    if(blocked)throw Object.assign(Error(),{code:'EACCES'})
  })
  async function mock(action){
    if(action==='get_login_info')return {user_id:100001}
    if(action==='get_friend_list')return [{user_id:200002}]
    sends++
    return {}
  }
  await assert.rejects(check('ack',grant,grant.account,mock,now),/lock_failed/)
  assert.equal(sends,0)
  blocked=false
  await assert.rejects(check('ack',grant,grant.account,mock,now),/unknown/)
  assert.equal(sends,1)
})

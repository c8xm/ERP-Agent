// HTTP input only on the shared container loopback. A single docker exec
// reader receives events over a private Unix socket, never over a published port.
const http = require('node:http')
const net = require('node:net')
const socket = '/tmp/trial.sock'

if (process.argv[2] === 'read') {
  net.connect(socket).pipe(process.stdout)
} else {
  let reader
  net.createServer(c => {
    if (reader) reader.destroy()
    reader = c
    c.write('{"connected":true}\n')
    c.on('error', () => c.destroy())
    c.on('close', () => { if (reader === c) reader = undefined })
  }).listen(socket)
  http.createServer(async (req, res) => {
    if (req.method !== 'POST' || req.url !== '/event') return res.writeHead(404).end()
    try {
      const chunks = []
      let size = 0
      for await (const chunk of req) {
        size += chunk.length
        if (size > 2097152) return res.writeHead(413).end()
        chunks.push(chunk)
      }
      const e = JSON.parse(Buffer.concat(chunks))
      if (e.post_type === 'message' && Array.isArray(e.message)) {
        if (!reader || reader.destroyed || reader.writableNeedDrain) return res.writeHead(503).end()
        const {user_id, self_id, message_id, message_type, group_id, post_type, sub_type, time} = e
        const {nickname, card, bot, role} = e.sender || {}
        const message = e.message.filter(s => ['reply', 'at', 'text'].includes(s.type))
          .map(({type, data}) => ({type, data: {id:data.id, qq:data.qq, text:data.text}}))
        const line = JSON.stringify({user_id, self_id, message_id, message_type, group_id,
          post_type, sub_type, time, message, has_other: message.length !== e.message.length,
          sender: {nickname, card, bot, role}})
        if (Buffer.byteLength(line) > 60000) return res.writeHead(413).end()
        reader.write(line + '\n')
      }
      res.writeHead(204).end()
    } catch { res.writeHead(400).end() }
  }).listen(18375, '127.0.0.1')
}

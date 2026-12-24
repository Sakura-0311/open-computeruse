'use strict';
const fs = require('fs');
const readline = require('readline');
if (JSON.stringify(process.argv.slice(2)) !== '["--acp"]') process.exit(2);
if (process.env.OCU_QA_FAKE_SECRET !== undefined) process.exit(3);
const input=readline.createInterface({input:process.stdin});
const send=(obj)=>process.stdout.write(JSON.stringify({jsonrpc:'2.0',...obj})+'\n');
input.on('line',line=>{
    const msg=JSON.parse(line);
    if(msg.method==='initialize'&&msg.id===1){send({id:1,result:{protocolVersion:1}});return;}
    if(msg.method==='session/new'&&msg.id===2&&msg.params.cwd===process.cwd()&&Array.isArray(msg.params.mcpServers)&&!msg.params.mcpServers.length&&!fs.readdirSync(process.cwd()).length){send({id:2,result:{sessionId:'node-qa'}});return;}
    if(msg.method==='session/prompt'&&msg.id===3&&msg.params.sessionId==='node-qa'&&msg.params.prompt.length===1&&msg.params.prompt[0].text==='instruction\n\nfixture request'){
        send({method:'session/update',params:{sessionId:'node-qa',update:{sessionUpdate:'agent_message_chunk',content:{type:'text',text:'node fixture'}}}});
        send({id:3,result:{stopReason:'end_turn'}});return;
    }
    if(msg.method==='session/cancel'){input.close();return;}
    process.exit(4);
});

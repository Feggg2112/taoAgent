const {chromium}=require('../.test-tools/node_modules/playwright-core')
const xlsx=require('../static/vendor/xlsx.full.min.js')
const assert=require('node:assert/strict')
async function test(){
 const browser=await chromium.launch({channel:'chrome'})
 const p=await browser.newPage({viewport:{width:1366,height:768}})
 p.setDefaultTimeout(6500)
 let errors=[]
 p.on('pageerror',e=>{errors.push(e.message);console.error(e.message)})
 p.on('response',async r=>{if(r.status()>=400)console.log(r.url(),r.status(),(await r.text()).slice(0,200))})
 try{
 await p.goto('http://127.0.0.1:8765/')
 await p.click('#sample')
 await p.waitForSelector('tbody td')
 assert.equal(await p.locator('tbody tr').count(),20)
 assert.match(await p.innerText('#pages'),/126 条 · 第 1 \/ 7/)
 async function send(id){
   await p.click(id)
   await p.click('#send')
   await p.waitForFunction(()=>!document.querySelector('#confirm').disabled)
   console.log((await p.innerText('#chat')).slice(-100))
 }
 await send('#pick')
 await p.fill('#search input[type=text]','100')
 await p.click('#search button.primary')
 await p.waitForFunction(()=>document.querySelectorAll('tbody tr').length===1)
 assert.match(await p.innerText('tbody'),/100/)
 await send('#paint')
 await p.waitForSelector('.striped')
 await p.click('#confirm')
 assert.equal(await p.isVisible('aside'),false)
 await p.click('#back')
 await p.click('#undo')
 await p.click('#search button:not(.primary)')
 await p.waitForFunction(()=>document.querySelectorAll('tbody tr').length===20)
 await p.reload()
 assert.equal(await p.isVisible('#view'),false)
 function upload(data){
   const wb=xlsx.utils.book_new()
   xlsx.utils.book_append_sheet(wb,xlsx.utils.aoa_to_sheet(data),'A')
   return p.setInputFiles('#file',{name:'test.xlsx',mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:Buffer.from(xlsx.write(wb,{type:'array',bookType:'xlsx'}))})
 }
 await upload([['x','x'],[1,2]])
 await p.waitForSelector('#chat .error')
 const names=['x','y','z',...Array.from({length:27},(_,i)=>'列'+i)]
 await upload([names,...Array.from({length:10000},(_,i)=>names.map((n,j)=>j?i+j:'ID'+(i+1)))])
 const start=Date.now()
 await p.waitForSelector('tbody td',{timeout:30000})
 console.log('10k x 30 first page ms',Date.now()-start)
 assert.equal(await p.locator('th').count(),30)
 await send('#pick')
 await p.waitForSelector('#search input')
 await p.fill('#search input','ID10000')
 await p.click('#search button.primary')
 await p.waitForFunction(()=>document.querySelectorAll('tbody tr').length===1)
 assert.equal(await p.locator('th').count(),3)
 for(const url of ['agents','models']){
  await p.goto('http://127.0.0.1:8765/'+url+'.html')
  await p.click('#new')
  await p.waitForSelector('dialog input')
 }
 assert.deepEqual(errors,[])
 console.log('browser passed')
 }catch(e){console.error((await p.innerText('body')).slice(0,600));throw e}
 finally{await browser.close()}
}
test().catch(e=>{console.error(e);process.exitCode=1})

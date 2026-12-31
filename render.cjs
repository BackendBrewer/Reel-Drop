// Render an isolated page. Only the Python parent may fetch same-origin resources.
const { createInterface } = require('node:readline')
const input = createInterface({ input:process.stdin })
const send = obj => process.stdout.write(JSON.stringify(obj)+'\n')
const pending = new Map()
const diagnostic={state:'unavailable',requests:0,failed:0}
const sources = new Set()
const media = /\.(mp4|mov|webm|m4v|m3u8|mpd|ogv)([?#]|$)/i
let count = 0, browser, started = false, finished = false

function add(url){
  if (typeof url==='string' && /^https?:\/\//i.test(url) && url.length<=8192 && sources.size<20)
    sources.add(url)
}
async function finish(){
  if(finished)return
  finished=true
  for(const resolve of pending.values())resolve({})
  send({sources:[...sources],diagnostic})
  if(browser)await browser.close().catch(()=>{})
  input.close()
  process.stdin.unref()
}
async function render({base,html}){
  const {chromium} = require('playwright-core')
  for(const channel of ['msedge','chrome']){
    try{
      browser=await chromium.launch({channel,chromiumSandbox:true,timeout:5500,
        proxy:{server:'http://127.0.0.1:1'},args:['--disable-background-networking','--disable-quic','--force-webrtc-ip-handling-policy=disable_non_proxied_udp']})
      break
    }catch{}
  }
  if(!browser)return
  diagnostic.state="starting"
  const context=await browser.newContext({serviceWorkers:'block',acceptDownloads:false})
  await context.routeWebSocket('**/*',socket=>socket.close())
  // A browser can launch while its sandboxed renderer never becomes ready.
  let startupTimer
  let page
  try {
    page = await Promise.race([
      context.newPage(),
      new Promise((_, reject) => {
        startupTimer = setTimeout(() => {
          diagnostic.state = 'timeout'
          reject(new Error('Renderer startup timed out'))
        }, 8000)
      })
    ])
  } finally {
    clearTimeout(startupTimer)
  }
  let downloadAction=false
  context.on('page',other=>{if(other!==page)other.close().catch(()=>{})})
  let initial=true, generating=false, navigations=0
  const headers={'Content-Security-Policy':"default-src 'none'; script-src 'self' 'unsafe-inline'; connect-src 'self'; media-src http: https:; frame-src 'none'; form-action 'none'; base-uri 'self'"}
  await context.route('**/*',async route=>{
    const request=route.request(),url=request.url(),type=request.resourceType()
    if(initial && type==='document'){
      initial=false
      return route.fulfill({contentType:'text/html; charset=utf-8',body:html,headers})
    }
    if(generating && request.method()!=='GET')diagnostic.needsSubmission=true
    if(downloadAction && type==='document' && request.method()==='GET'){
      if(media.test(url))add(url)
      else if(url.startsWith('https://'))diagnostic.destination=url
      return route.abort()
    }
    if(media.test(url)||type==='media'){
      add(url)
      return route.abort()
    }
    const navigation=generating && type==='document' && request.frame()===page.mainFrame() && navigations<2
    if((!navigation&&!['script','xhr','fetch'].includes(type))||request.method()!=='GET'||new URL(url).origin!==new URL(base).origin||count>=96)
      return route.abort()
    if(navigation)navigations++
    const id=++count
    diagnostic.requests=count
    const res=await new Promise(resolve=>{pending.set(id,resolve);send({id,url,navigation})})
    if(res.media){add(url);return route.abort()}
    if(!res.body){diagnostic.failed++;return route.abort()}
    return route.fulfill({body:Buffer.from(res.body,'base64'),contentType:res.mime,headers:navigation?headers:{}})
  })
  await page.goto(base,{waitUntil:'commit',timeout:4500})
  diagnostic.state='loading'
  await page.waitForLoadState('domcontentloaded',{timeout:15500}).catch(()=>{})
  await page.waitForLoadState('networkidle',{timeout:3500}).catch(()=>{})
  await page.waitForTimeout(2600)
  diagnostic.state='rendered'
  const pageText=await page.locator('body').innerText({timeout:1500})
  diagnostic.manualLink=/\bgenerate\s+(?:a\s+)?(?:secure\s+)?download\s+link\b/i.test(pageText)
  // Only request a link using the host's own visible, unambiguous public action.
  // The route above still disallows POST, form submissions and authenticated contexts.
  const generate=page.getByRole('button',{name:/^generate (?:a )?(?:secure )?download link$/i})
  const challenge=/captcha|verify (?:you are|you're) human|sign in to (?:continue|download)|password required/i
  if(diagnostic.manualLink && !challenge.test(pageText) && await generate.count()===1 &&
     await generate.isVisible() && await generate.isEnabled()){
    generating=true
    diagnostic.clicked=await generate.click({timeout:1800,noWaitAfter:true}).then(()=>true,()=>false)
    await page.waitForTimeout(900)
    await page.waitForLoadState('domcontentloaded',{timeout:10000}).catch(()=>{})
    await page.waitForLoadState('networkidle',{timeout:3000}).catch(()=>{})
    await page.waitForTimeout(2400)
    const resultText=await page.locator('body').innerText({timeout:1500})
    diagnostic.verification=challenge.test(resultText)
    if(diagnostic.clicked && page.url()!==base && new URL(page.url()).origin===new URL(base).origin &&
       !diagnostic.verification && !resultText.includes('ERR_FAILED') && /direct download|direct worker download/i.test(resultText)){
      diagnostic.optionsPage=page.url()
    }
    const direct=page.getByRole('button',{name:/^(?:direct (?:worker )?download|download (?:file|now))$/i})
    if(!diagnostic.verification && await direct.count()===1 && await direct.isVisible() && await direct.isEnabled()){
      downloadAction=true
      diagnostic.direct=await direct.click({timeout:1800,noWaitAfter:true}).then(()=>true,()=>false)
      await page.waitForTimeout(2600)
    }
    diagnostic.waiting=/please wait|seconds remaining|try again in/i.test(resultText)
  }
  diagnostic.routes=await page.locator('a[href]').evaluateAll(nodes=>nodes
    .filter(n=>n.getClientRects().length && !n.relList.contains('sponsored'))
    .map(n=>[n.href,(n.innerText||n.getAttribute('aria-label')||n.querySelector('img')?.alt||'').trim().slice(0,120)])
    .filter(([url,text])=>/^https?:/i.test(url)&&url.length<8192&&/download|watch|mirror|direct|\d{3,4}p/i.test(text))
    .slice(0,12))

  const urls=await page.locator('video,video source,iframe,a[download]').evaluateAll(nodes=>nodes.slice(0,40)
    .flatMap(n=>n.tagName==='A'?[n.href]:[n.currentSrc,n.src,n.dataset.src])
    .filter(Boolean).map(u=>new URL(u,document.baseURI).href))
  urls.forEach(add)
}
input.on('line',line=>{
  const msg=JSON.parse(line)
  if(!started){
    started=true
    render(msg).catch(e=>{diagnostic.error=e.name;diagnostic.code=e.code}).finally(finish)
  }else{
    pending.get(msg.id)?.(msg)
    pending.delete(msg.id)
  }
})
setTimeout(()=>process.exit(1),48000).unref()


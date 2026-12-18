importScripts('../vendor/xlsx.full.min.js','query-engine.js')
let book,query
const pad=n=>String(n).padStart(2,'0')
function sample(){
  const data=[['客户名称','订单编号','销售金额','订单状态','创建日期','所属区域']]
  for(let i=1;i<=126;i++)data.push([
    ['云帆科技','远山设计','星海商贸','青禾实业','晨光电子','风禾文化'][i%6]+' '+String(i).padStart(3,'0'),
    String(i).padStart(6,'0'),((i*136737)%3400000)/100,
    ['已完成','待付款','已完成','已取消'][i%4],'2026-'+pad(1+(i%12))+'-'+pad(1+(i%28)),['华北','华东','华南'][i%3]])
  const wb=XLSX.utils.book_new()
  XLSX.utils.book_append_sheet(wb,XLSX.utils.aoa_to_sheet(data),'A')
  return XLSX.write(wb,{type:'array',bookType:'xlsx'})
}
function csvBook(buffer){
  let text
  try{
    text=new TextDecoder('utf-8',{fatal:true}).decode(buffer)
  }catch{
    try{text=new TextDecoder('gbk',{fatal:true}).decode(buffer)}
    catch{throw Error('CSV 编码无法识别，请另存为 UTF-8 或 GBK')}
  }
  if(!text.trim())throw Error('CSV 文件为空')
  if(text.includes('\0'))throw Error('请使用 UTF-8 或 GBK 编码的 CSV')
  return XLSX.read(text,{type:'string',raw:true,FS:',',sheets:0})
}
function parse(sheet,csv=false){
  query=null
  const ws=book.Sheets[sheet]
  if(!ws?.['!ref']) throw Error('工作表为空，请切换工作表')
  const range=XLSX.utils.decode_range(ws['!ref'])
  if((range.e.r-range.s.r+1)*(range.e.c-range.s.c+1)>5000000)throw Error('工作表范围超过 300 万个单元格，请裁剪空白区域')
  const cell=(r,c)=>ws[XLSX.utils.encode_cell({r,c})]
  const names=[]
  for(let c=range.s.c;c<=range.e.c;c++){
    const name=String(cell(range.s.r,c)?.v??'').trim()
    if(!name||names.includes(name))throw Error('表头为空或重复，请检查第 '+(c+1)+' 列')
    names.push(name)
  }
  let missing=0
  const rows=[]
  const codes=names.map(n=>/编号|编码|单号|代码|电话|^id$/i.test(n))
  for(let r=range.s.r+1;r<=range.e.r;r++){
    const row=names.map((n,i)=>{
      const c=cell(r,i+range.s.c)
      if(c?.f&&(c.v==null||c.t==='z'))missing++
      if(c?.t==='e')missing++
      if(c?.v==null||c.t==='e'||c.v==='') return null
      if(codes[i]||c.t==='n'&&/^0\d/.test(c.w||''))return String(c.w??c.v)
      if(c.t==='n'&&XLSX.SSF.is_date(c.z||'')){
        const d=XLSX.SSF.parse_date_code(c.v,{date1904:!!book.Workbook?.WBProps?.date1904})
        if(d)return d.y+'-'+pad(d.m)+'-'+pad(d.d)
      }
      return c.v
    })
    if(row.some(v=>v!==null))rows.push(row)
  }
  if(!rows.length)throw Error(missing?'公式缺少缓存值或单元格错误，请在 Excel 中重算并保存':'工作表无数据行')
  const fields=names.map((name,i)=>{
    let values=rows.map(r=>r[i]).filter(v=>v!==null)
    if(csv&&!codes[i]&&values.length){
      // Convert only uniform columns, preserving padded identifiers and long digit strings.
      const numeric=values.every(v=>/^[+-]?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(v)&&
        String(v).replace(/\D/g,'').length<=15&&Number.isFinite(Number(v)))
      const convert=numeric?Number:values.every(v=>/^(true|false)$/i.test(v))?v=>/^true$/i.test(v):null
      if(convert){
        for(const row of rows)if(row[i]!=null)row[i]=convert(row[i])
        values=values.map(convert)
      }
    }
    let type='string'
    if(values.length&&!codes[i]){
      if(values.every(v=>typeof v==='number'))type='number'
      else if(values.every(v=>typeof v==='boolean'))type='boolean'
      else if(values.every(v=>/^\d{4}-\d\d-\d\d$/.test(v)&&Number.isFinite(Date.parse(v))))type='date'
    }
    if(type==='string')for(const row of rows)if(row[i]!=null)row[i]=String(row[i])
    const count=new Set(values).size
    return {name,type,enumHint:count>0&&count<=20&&count<values.length}
  })
  query=engine(fields,rows)
  postMessage({kind:'ready',sheet,fields,count:rows.length,missing})
}
onmessage=({data:d})=>{
  try{
    if(d.kind==='open'){
      book=d.csv?csvBook(d.buffer):XLSX.read(d.sample?sample():d.buffer,{type:'array',cellNF:true,sheetStubs:true})
      const sheets=book.SheetNames.filter((n,i)=>!book.Workbook?.Sheets?.[i]?.Hidden)
      if(!sheets.length)throw Error('没有可见工作表')
      postMessage({kind:'sheets',sheets})
      parse(sheets[0],d.csv)
    }else if(d.kind==='sheet')parse(d.sheet)
    else if(query)postMessage({kind:'result',id:d.id,...query(d)})
  }catch(e){postMessage({kind:'error',message:e.message||'无法解析，请检查工作簿'})}
}

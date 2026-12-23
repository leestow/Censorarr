(() => {
  // Bulk "Clean subtitles" action for the Library table and the Settings backfill button.
  // Both queue subtitles-only clean-subtitles jobs (no transcription). They are disabled,
  // with the server's reason as a hint, when CLEAN subtitles or Subtitle Assist are off.
  async function request(path,options={}){
    const r=await fetch(path,{credentials:'same-origin',headers:{'Content-Type':'application/json'},...options});
    let data={};try{data=await r.json()}catch(_){ }
    if(!r.ok)throw new Error(data.detail||data.error||`HTTP ${r.status}`);return data;
  }
  const availability=()=>request('/api/clean-subtitles/backfill?count=false');
  const afterQueue=()=>{
    if(typeof window.refreshQueueMini==='function')window.refreshQueueMini();
    if(typeof window.refreshHistory==='function')window.refreshHistory();
    if(typeof window.refresh==='function')window.refresh();
  };
  function setAvailable(el,status,hint){
    el.disabled=!status.available;
    el.title=status.available?hint:(status.reason||'CLEAN subtitles are unavailable');
  }

  // --- Library bulk action ---------------------------------------------------------------
  const BULK_HINT='Queue a subtitles-only CLEAN subtitle job for each selected title (no transcription)';
  window.bulkCleanSubtitles=async function(){
    const paths=[...document.querySelectorAll('.histCheck:checked')].map(x=>x.value);
    if(!paths.length)return alert('Select at least one title.');
    if(!confirm('Clean subtitles for '+paths.length+' selected title(s)?\n\nAdds or replaces the CLEAN subtitle track without re-transcribing. CLEAN audio and every other track are kept as-is.'))return;
    try{
      const result=await request('/api/bulk',{method:'POST',body:JSON.stringify({action:'clean-subtitles',paths})});
      afterQueue();
      const skipped=result.skipped||[];
      if(skipped.length)alert('Queued '+result.count+' CLEAN subtitle job(s). Skipped '+skipped.length+':\n\n'+
        skipped.map(x=>x.path.split('/').pop()+': '+x.reason).join('\n'));
      return result;
    }catch(e){alert('Could not queue CLEAN subtitle jobs:\n\n'+(e?.message||String(e)))}
  };
  function addBulkButton(){
    const reset=[...document.querySelectorAll('#libraryPane button')].find(b=>(b.getAttribute('onclick')||'').includes("bulk('reset')"));
    if(!reset||document.getElementById('bulkCleanSubtitlesBtn'))return null;
    const btn=document.createElement('button');
    btn.id='bulkCleanSubtitlesBtn';btn.type='button';btn.textContent='Clean subtitles selected';btn.title=BULK_HINT;
    btn.addEventListener('click',()=>window.bulkCleanSubtitles());
    reset.insertAdjacentElement('afterend',btn);
    return btn;
  }

  // --- Settings backfill -----------------------------------------------------------------
  const BACKFILL_HINT='Queue every processed title that has no CLEAN subtitle yet';
  window.backfillCleanSubtitles=async function(){
    const btn=document.getElementById('cleanSubtitleBackfillBtn'),note=document.getElementById('cleanSubtitleBackfillNote');
    if(btn)btn.disabled=true;if(note)note.textContent='Counting processed titles without a CLEAN subtitle…';
    try{
      const status=await request('/api/clean-subtitles/backfill');
      if(!status.available){if(note)note.textContent=status.reason||'CLEAN subtitles are unavailable';return}
      if(!status.count){if(note)note.textContent='Every processed title already has a CLEAN subtitle.';return}
      if(!confirm('Queue CLEAN subtitle jobs for '+status.count+' processed title(s) without a CLEAN subtitle?\n\nJobs run one at a time through the normal queue, without re-transcribing, and can be stopped.')){if(note)note.textContent='Nothing queued.';return}
      const result=await request('/api/clean-subtitles/backfill',{method:'POST',body:JSON.stringify({confirm:true})});
      const skipped=(result.skipped||[]).length;
      if(note)note.textContent='Queued '+result.count+' CLEAN subtitle job(s).'+(skipped?' Skipped '+skipped+' (awaiting review).':'');
      afterQueue();
    }catch(e){if(note)note.textContent='Backfill failed: '+(e?.message||String(e))}
    finally{refreshAvailability()}
  };
  function addBackfillBlock(){
    const pane=document.getElementById('settingsPane');
    if(!pane||document.getElementById('cleanSubtitleBackfill'))return null;
    const anchor=document.getElementById('cleanSubtitleSection')||[...pane.querySelectorAll('.section')].find(s=>s.querySelector('h3')?.textContent.trim()==='CLEAN audio');
    const block=document.createElement('div');
    block.className='section';block.id='cleanSubtitleBackfill';
    block.innerHTML='<h3>CLEAN subtitle backfill</h3>'+
      '<div class="setting-callout">Clean the subtitles of titles Censorarr already processed (including "no profanity" results) without re-transcribing. You will see how many titles will be queued before anything starts.</div>'+
      '<div class="row"><button type="button" id="cleanSubtitleBackfillBtn"></button><span class="muted" id="cleanSubtitleBackfillNote" style="margin-left:8px"></span></div>';
    const btn=block.querySelector('button');btn.textContent='Clean subtitles for processed library';btn.title=BACKFILL_HINT;
    btn.addEventListener('click',()=>window.backfillCleanSubtitles());
    if(anchor)anchor.insertAdjacentElement('afterend',block);else (pane.querySelector('.panel')||pane).appendChild(block);
    return block;
  }

  let pending=null;
  function refreshAvailability(){
    if(pending)return pending;
    pending=availability().then(status=>{
      const bulk=document.getElementById('bulkCleanSubtitlesBtn');if(bulk)setAvailable(bulk,status,BULK_HINT);
      const back=document.getElementById('cleanSubtitleBackfillBtn');if(back)setAvailable(back,status,BACKFILL_HINT);
      const note=document.getElementById('cleanSubtitleBackfillNote');
      if(note&&!status.available)note.textContent=status.reason||'';
      else if(note&&note.textContent===(status.reason||''))note.textContent='';
    }).catch(()=>{}).finally(()=>{pending=null});
    return pending;
  }
  function install(){
    const added=[addBulkButton(),addBackfillBlock()].some(Boolean);
    if(added)refreshAvailability();
  }
  // Settings are saved without a page reload: re-check availability after a save and
  // whenever Library/Settings opens.
  function wrapOnce(name,after){
    const original=window[name];
    if(typeof original!=='function'||original.fsCleanSubsBackfill)return;
    const wrapped=function(...args){
      const out=original.apply(this,args);
      Promise.resolve(out).finally(()=>after(...args));
      return out;
    };
    wrapped.fsCleanSubsBackfill=true;
    window[name]=wrapped;
  }
  function wrapHooks(){
    wrapOnce('showPane',name=>{if(name==='library'||name==='settings')refreshAvailability()});
    wrapOnce('saveSettings',()=>refreshAvailability());
  }
  const start=()=>{wrapHooks();install();new MutationObserver(()=>install()).observe(document.body,{childList:true,subtree:true})};
  if(document.body)start();else document.addEventListener('DOMContentLoaded',start);
})();

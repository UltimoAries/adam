"""Read-only preview of the saved artwork, using the synthetic browser server."""
import json


async def check_artwork(js,cdp,until,screenshot,actions):
    await until("document.querySelector('#floorArtwork').dataset.artworkReady==='true'")
    snapshot = await js("fetch('/api/map/lights').then(r=>r.json())")
    assert snapshot['viewport']==dict(x=0,y=0,width=1000,height=700)
    assert not any(r.get('outdoor') for r in snapshot['rooms'])
    # Compare the original and processed corner pixels in the same browser.
    pixels = await js("""(async()=>{
        const original=new Image();original.src='/api/map/background';await original.decode();
        const shown=document.querySelector('#floorArtwork');await shown.decode();
        const c=document.createElement('canvas');c.width=original.naturalWidth;c.height=original.naturalHeight;
        const g=c.getContext('2d');g.drawImage(original,0,0);const before=g.getImageData(0,0,c.width,c.height).data;
        g.clearRect(0,0,c.width,c.height);g.drawImage(shown,0,0);const after=g.getImageData(0,0,c.width,c.height).data;
        let removed=0,changedColor=0,whiteKept=0;
        for(let i=0;i<before.length;i+=4){
            if(before[i+3] && after[i+3]===0) removed++;
            else if(before[i+3]===255 && after[i+3]===255){
                if(before[i]!==after[i] || before[i+1]!==after[i+1] || before[i+2]!==after[i+2]) changedColor++;
                if(Math.min(before[i],before[i+1],before[i+2])>=245) whiteKept++;
            }
        }
        return {removed,changedColor,whiteKept,topLeftAlpha:after[3],width:c.width,height:c.height};
    })()""")
    assert pixels['removed']>0 and pixels['topLeftAlpha']==0,pixels
    assert pixels['changedColor']==0 and pixels['whiteKept']>0,pixels
    await screenshot('current-map-background.png')
    await js("document.body.classList.add('wall-display')")
    await screenshot('current-map-wall.png')
    await js("document.body.classList.remove('wall-display');document.querySelector('#openMapMaker').click()")
    await until("document.querySelector('#makerImage').dataset.artworkReady==='true'")
    assert await js("document.querySelectorAll('#makerZones option').length")==len(snapshot['rooms'])
    await screenshot('current-map-editor.png')
    await js("document.querySelector('#cancelMap').click()")
    assert await actions()==[]
    await js("fetch('/api/auth/logout',{method:'POST'})")
    await until("document.querySelector('#mapDashboard').hidden")
    assert await js("document.querySelector('#floorArtwork').getAttribute('src')") is None
    assert await js("document.querySelector('#makerImage').getAttribute('src')") is None
    print(json.dumps(dict(white_background_transparent=True,interior_whites_preserved=True,
                         color_pixels_unchanged=True,only_saved_zones=True,logout_clears=True,**pixels)))

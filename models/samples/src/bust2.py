import numpy as np, math
N=128
th = np.linspace(0, 2*np.pi, N, endpoint=False)
def interp(keys, z):
    zs=[k[0] for k in keys]; vals=np.array([k[1:] for k in keys])
    return [np.interp(z, zs, vals[:,i]) for i in range(vals.shape[1])]
def smooth_keys(keys, zs):
    # monotone cubic-ish: interpolate then smooth with a small moving average
    arr=np.array([interp(keys,z) for z in zs]); k=5
    pad=np.pad(arr,((k,k),(0,0)),mode='edge')
    ker=np.ones(2*k+1)/(2*k+1)
    return np.stack([np.convolve(pad[:,i],ker,mode='valid') for i in range(arr.shape[1])],1)
def g(x,z,cx,cz,sx,sz): return np.exp(-((x-cx)/sx)**2-((z-cz)/sz)**2)
def section(a,f,b,n=2.4):
    c,s=np.cos(th),np.sin(th)
    x=a*np.sign(c)*np.abs(c)**(2/n)
    y=np.where(s<0,f,b)*np.sign(s)*np.abs(s)**(2/n)
    return x,y
def fmt(x,y): return "["+",".join(f"({a:.3f},{b:.3f})" for a,b in zip(x,y))+"]"

# ---------------- HEAD + NECK ----------------
hk=[(26,4.7,4.5,4.9),(36.5,4.6,4.4,4.8),(38.0,5.0,5.6,4.9),(39.0,5.5,7.2,5.0),(40.5,6.0,8.5,5.3),
    (42.5,6.4,8.9,5.8),(44.5,6.8,8.9,6.6),(47,7.2,8.6,7.6),(49,7.35,8.3,8.4),(51.5,7.45,8.8,8.9),
    (54,7.5,8.6,9.2),(57,7.2,7.8,9.0),(60,6.0,6.1,7.6),(62,3.9,3.7,5.0),(63.1,1.3,1.3,1.6)]
zs=np.concatenate([np.arange(26,37,1.0),np.arange(37,63.0,0.22),[63.1]])
P=smooth_keys(hk,zs)
P[-1]=interp(hk,63.1)
stations=[]
for z,(a,f,b) in zip(zs,P):
    x,y=section(a,f,b,2.3 if z>36 else 2.0)
    r=np.hypot(x,y); ux,uy=x/np.maximum(r,1e-6),y/np.maximum(r,1e-6)
    front=np.clip(-uy,0,1)**1.5
    d=np.zeros(N)
    if 37<z<53:
        # nose
        nh=np.interp(z,[44.2,44.9,45.7,46.6,49,51.2,52],[0,1.9,2.7,2.4,1.3,0.55,0])
        nw=np.interp(z,[44,46,51],[1.35,1.2,1.0])
        d+=nh*np.exp(-(x/nw)**2)
        d+=1.0*g(x,z,1.35,45.1,0.65,0.6)+1.0*g(x,z,-1.35,45.1,0.65,0.6)
        # eye sockets + eyelids/eyeballs
        for sx in (2.9,-2.9):
            d+=-1.6*g(x,z,sx,49.1,1.65,1.1)+1.0*g(x,z,sx,49.0,1.0,0.62)
            d+=0.4*g(x,z,sx*0.95,49.75,1.15,0.3)
        # brow
        d+=0.55*g(x,z,0,51.3,4.6,0.7)
        # cheekbones / gaunt hollows
        for sx in (4.7,-4.7):
            d+=0.55*g(x,z,sx,47.6,1.4,1.0)-0.75*g(x,z,sx*0.9,44.3,1.5,1.4)
        # mouth
        d+=0.45*g(x,z,0,43.15,1.7,0.42)+0.55*g(x,z,0,41.95,1.45,0.42)-0.5*g(x,z,0,42.55,1.85,0.16)
        d+=-0.3*g(x,z,0,41.05,1.2,0.35)+0.85*g(x,z,0,39.9,1.7,0.9)
        # nasolabial creases
        for sx in (1,-1):
            cx=sx*(1.9+0.35*(45-z)); d+=-0.28*np.exp(-((x-cx)/0.35)**2)*((z>42)&(z<45.2))
    if 26<z<37:
        # neck tendons, adam's apple
        for sx in (2.3,-2.3): d+=0.45*np.exp(-((x-sx)/0.9)**2)
        d+=0.4*g(x,z,0,35.2,0.9,1.0)
    d*=front
    # hair: above a receding hairline; meridian lock ridges combed forward
    ang=np.arctan2(y,x)
    hl=np.interp(-uy,[-1,-0.3,0.4,0.75,1],[44.0,48.5,55.8,56.6,55.6])   # hairline z by facing
    hm=np.clip((z-hl)/0.45,0,1)*(z<62.9)
    lock=0.42+0.22*np.maximum(0,np.sin(ang*30+0.8*z))+0.12*np.sin(ang*11-1.3*z)
    d+=hm*lock
    x2=x+ux*d; y2=y+uy*d
    stations.append((z,x2,y2))
head_loft="loft(["+",\n  ".join(f"({z:.3f}, {fmt(x,y)})" for z,x,y in stations)+"], segs=128)"

# ---------------- CHEST with toga ----------------
ck=[(14,11.0,7.0,5.6),(17,14.6,8.2,6.4),(21,16.8,8.6,7.0),(25,18.0,8.4,7.4),(28.5,18.3,7.8,7.6),
    (31,17.0,6.8,7.2),(33,13.6,5.7,6.2),(34.5,8.6,5.0,5.5),(35.3,5.2,4.5,4.8),(36.2,3.9,3.7,4.1)]
zc=np.arange(14,36.21,0.15)
C=smooth_keys(ck,zc)
cst=[]
dirv=np.array([29.0,-16.0]); dirv/=np.linalg.norm(dirv); nrm=np.array([-dirv[1],dirv[0]])
for z,(a,f,b) in zip(zc,C):
    x,y=section(a,f,b,2.6)
    r=np.hypot(x,y); ux,uy=x/r,y/r
    front=np.clip(-uy+0.25,0,1)
    s=( (x+15)*nrm[0]+(z-31)*nrm[1] )   # distance from sash axis
    band=np.clip(1-np.abs(s)/7.5,0,1)**0.6
    folds=0.6+0.45*(1+np.cos(2*np.pi*s/3.4))
    d=band*folds*front
    # sternal notch + clavicles
    d+=(-0.7*g(x,z,0,34.0,1.3,1.0)+0.4*g(x,z,5,32.6,3.5,0.6)+0.4*g(x,z,-5,32.6,3.5,0.6))*np.clip(-uy,0,1)
    cst.append((z,x+ux*d,y+uy*d))
chest_loft="loft(["+",\n  ".join(f"({z:.3f}, {fmt(x,y)})" for z,x,y in cst)+"], segs=128)"

out=f'''units("cm")
# Roman marble portrait bust (Late Republican style), faces -Y. Head and chest are lofts of computed sections.
head = {head_loft}
  | smooth(angle=80)
  | mat("marble", color=(0.93,0.91,0.87), roughness=0.42)
ears = sphere(2.7) | scale(0.42, 0.75, 1.15) | move(7.15, 0.9, 47.8) | add(sphere(2.7) | scale(0.42, 0.75, 1.15) | move(-7.15, 0.9, 47.8)) | cut(sphere(1.2) | scale(0.4, 0.75, 1.15), at=[(8.35, 0.6, 47.8), (-8.35, 0.6, 47.8)]) | smooth(angle=80) | mat("marble", color=(0.93,0.91,0.87), roughness=0.42)
bust = {chest_loft}
  | smooth(angle=80)
  | mat("marble", color=(0.93,0.91,0.87), roughness=0.42)
socle = revolve([(0,0),(9.5,0),(9.5,1.6),(8.6,2.2),(6.2,3.4),(4.6,5.6),(4.0,8.4),(4.4,9.6),(5.6,10.6),(7.2,11.6),(7.6,13.2),(7.2,14.05),(0,14.05)], segs=64)
  | smooth(angle=40)
  | mat("marble2", color=(0.86,0.84,0.8), roughness=0.5)
tabula = box(10, 1.2, 1.4, at=(0, -9.15, 0.8)) | bevel(all, 0.15) | mat("marble2", color=(0.86,0.84,0.8), roughness=0.5)
inscription = text3d("C IVLIVS CAESAR", height=0.75, depth=0.12) | rot(90, 0, 0) | scale(1,1,1) | move(0, -9.75, 0.8) | mat("lead", color=(0.25,0.24,0.23), roughness=0.6)
'''
open("bust.sculta","w").write(out)
print(len(out)//1024,"KB")

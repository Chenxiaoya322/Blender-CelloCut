// Endpoint QEM. Input and output indices always refer to the original mesh.
#include <algorithm>
#include <cmath>
#include <queue>
#include <vector>
using namespace std;
struct V {
    double x,y,z;
    V operator-(V b) const {return {x-b.x,y-b.y,z-b.z};}
    V operator+(V b) const {return {x+b.x,y+b.y,z+b.z};}
    V operator*(double s) const {return {x*s,y*s,z*s};}
    double dot(V b) const {return x*b.x+y*b.y+z*b.z;}
    V cross(V b) const {return {y*b.z-z*b.y,z*b.x-x*b.z,x*b.y-y*b.x};}
    double sq() const {return dot(*this);}
};
struct UV {float u,v;};
double area(UV a,UV b,UV c){
    return (double(b.u)-a.u)*(double(c.v)-a.v)-(double(b.v)-a.v)*(double(c.u)-a.u);
}
// Packed symmetric matrix for [x,y,z,u,v,1].
struct Quad {
    double m[21]{};
    void add(V n,double u,double v,double d,double weight){
        double a[]={n.x,n.y,n.z,u,v,d};
        int k=0;
        for(int i=0;i<6;i++) for(int j=0;j<=i;j++)
            m[k++]+=weight*a[i]*a[j]*(i==j?1:2);
    }
    double eval(V p,UV t) const {
        double a[]={p.x,p.y,p.z,t.u,t.v,1},cost=0;
        int k=0;
        for(int i=0;i<6;i++) for(int j=0;j<=i;j++) cost+=m[k++]*a[i]*a[j];
        return max(0.,cost);
    }
};
struct Face {
    int v[3];
    bool has(int a)const{return v[0]==a||v[1]==a||v[2]==a;}
    int index(int a)const{return v[0]==a?0:v[1]==a?1:2;}
};
struct Vertex {
    V p;
    vector<int> faces;
    int corner=-1,version=0;
    bool locked=false;
};
struct Candidate {
    double cost;
    int a,b,va,vb;
    bool operator<(const Candidate& other)const{return cost>other.cost;}
};
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT
#endif
extern "C" EXPORT int simplify(int nv,int nf,int layers,int target,const float* xyz,
    Face* faces,const int* mat,const UV* uv,const unsigned char* pinned,
    volatile int* cancel) try {
    if(nv<=0||nf<=0||layers<0||target<1) return -3;
    vector<Vertex> vs(nv);
    int stride=max(1,layers);
    vector<Quad> q(size_t(nv)*stride);
    auto tex=[&](int c,int l){return uv[size_t(c)*layers+l];};
    auto val=[&](int i,int l){return layers?tex(vs[i].corner,l):UV{};};
    V lo{},hi{};
    for(int i=0;i<nv;i++){
        V p=vs[i].p={xyz[3*i],xyz[3*i+1],xyz[3*i+2]};
        vs[i].locked=pinned[i];
        if(!i) lo=hi=p;
        lo={min(lo.x,p.x),min(lo.y,p.y),min(lo.z,p.z)};
        hi={max(hi.x,p.x),max(hi.y,p.y),max(hi.z,p.z)};
    }
    double diagonal=sqrt((hi-lo).sq());
    if(!diagonal) return nf;
    for(auto& v:vs) v.p=(v.p-lo)*(1/diagonal);
    for(int f=0;f<nf;f++){
        if(*cancel) return -1;
        auto& t=faces[f];
        for(int i:t.v) if(i<0||i>=nv) return -3;
        if(t.v[0]==t.v[1]||t.v[1]==t.v[2]||t.v[2]==t.v[0]) return -3;
        for(int j=0;j<3;j++){
            int i=t.v[j],c=3*f+j;
            auto& v=vs[i];
            v.faces.push_back(f);
            if(v.corner<0) v.corner=c;
            // Compare every incident corner, also catching seams at split fans.
            if(mat[f]!=mat[v.corner/3]) v.locked=true;
            for(int l=0;l<layers;l++){
                UV a=val(i,l),b=tex(c,l);
                if(a.u!=b.u||a.v!=b.v) v.locked=true;
            }
        }
        V p=vs[t.v[0]].p,e=vs[t.v[1]].p-p,h=vs[t.v[2]].p-p,n=e.cross(h);
        double w=sqrt(n.sq());
        if(w<1e-20){for(int i:t.v) vs[i].locked=true;continue;}
        n=n*(1/w);
        V g1=h.cross(n)*(1/w),g2=n.cross(e)*(1/w);
        for(int l=0;l<stride;l++){
            Quad plane;
            if(!l) plane.add(n,0,0,-n.dot(p),w);
            if(layers){
                UV a=tex(3*f,l),b=tex(3*f+1,l),c=tex(3*f+2,l);
                // Affine UV prediction on the source triangle's tangent plane.
                V gu=g1*(b.u-a.u)+g2*(c.u-a.u);
                V gv=g1*(b.v-a.v)+g2*(c.v-a.v);
                plane.add(gu,-1,0,a.u-gu.dot(p),w*.25/layers);
                plane.add(gv,0,-1,a.v-gv.dot(p),w*.25/layers);
            }
            for(int i:t.v) for(int k=0;k<21;k++) q[i*stride+l].m[k]+=plane.m[k];
        }
    }
    // Require two oppositely oriented uses per edge. Lock BOTH ends of a
    // discontinuity even if only one of the two endpoint UVs differs.
    vector<unsigned char> lock(nv);
    vector<int> count(nv),balance(nv),first(nv),neighbors;
    for(int a=0;a<nv;a++){
        if(*cancel) return -1;
        neighbors.clear();
        for(int f:vs[a].faces){
            auto& t=faces[f];
            int j=t.index(a);
            for(int d:{1,2}){
                int b=t.v[(j+d)%3];
                if(!count[b]++){neighbors.push_back(b);first[b]=3*f+(j+d)%3;}
                balance[b]+=d==1?1:-1;
                for(int l=0;l<layers;l++){
                    UV x=tex(first[b],l),y=tex(3*f+(j+d)%3,l);
                    if(x.u!=y.u||x.v!=y.v) lock[a]=1;
                }
            }
        }
        for(int b:neighbors){
            if(count[b]!=2||balance[b]) lock[a]=1;
            count[b]=balance[b]=0;
        }
    }
    for(int i=0;i<nv;i++) vs[i].locked|=lock[i];
    priority_queue<Candidate> heap;
    auto cost=[&](int a,int b){
        double c=(vs[a].p-vs[b].p).sq()*1e-9;
        for(int l=0;l<stride;l++) c+=q[a*stride+l].eval(vs[b].p,val(b,l));
        return c;
    };
    auto offer=[&](int a,int b){
        if(vs[a].locked||vs[b].locked) return;
        double x=cost(a,b),y=cost(b,a);
        if(y<x) swap(a,b);
        heap.push({min(x,y),a,b,vs[a].version,vs[b].version});
    };
    for(int f=0;f<nf;f++) for(int j=0;j<3;j++){
        int a=faces[f].v[j],b=faces[f].v[(j+1)%3];
        if(*cancel) return -1;
        if(a<b) offer(a,b);
    }
    auto valid=[&](int a,int b){
        int shared=0,common=0;
        for(int f:vs[a].faces){
            auto& t=faces[f];
            int j=t.index(a),x=t.v[(j+1)%3],y=t.v[(j+2)%3];
            if(x!=b && any_of(vs[b].faces.begin(),vs[b].faces.end(),[&](int r){return faces[r].has(x);})) common++;
            if(t.has(b)){shared++;continue;}
            for(int r:vs[b].faces) if(faces[r].has(x)&&faces[r].has(y)) return false;
            V edge=vs[y].p-vs[x].p;
            V old=edge.cross(vs[a].p-vs[x].p),next=edge.cross(vs[b].p-vs[x].p);
            if(old.dot(next)<=1e-8*old.sq()) return false;
            for(int l=0;l<layers;l++){
                UV u=vs[x].locked?tex(3*f+(j+1)%3,l):val(x,l);
                UV v=vs[y].locked?tex(3*f+(j+2)%3,l):val(y,l);
                double before=area(u,v,val(a,l)),after=area(u,v,val(b,l));
                if(before!=0 && before*after<=1e-7*before*before) return false;
            }
        }
        return shared==2&&common==2;
    };
    int live=nf;
    while(live-2>=target&&!heap.empty()){
        if(*cancel) return -1;
        auto [score,a,b,va,vb]=heap.top();heap.pop();
        if(vs[a].version!=va||vs[b].version!=vb) continue;
        if(!valid(a,b)){
            // Requeue the reverse direction at its own price.
            double reverse=cost(b,a);
            if(score<reverse){
                heap.push({reverse,b,a,vb,va});
                continue;
            }
            if(score!=reverse||!valid(b,a)) continue;
            swap(a,b);
        }
        for(int f:vs[a].faces){
            auto& t=faces[f];
            if(t.has(b)){
                for(int i:t.v) if(i!=a){
                    auto& list=vs[i].faces;
                    list.erase(find(list.begin(),list.end(),f));
                }
                t.v[0]=-1;live--;
            }else{
                t.v[t.index(a)]=b;
                vs[b].faces.push_back(f);
            }
        }
        vs[a].version++;vs[b].version++;
        for(int l=0;l<stride;l++) for(int k=0;k<21;k++)
            q[b*stride+l].m[k]+=q[a*stride+l].m[k];
        for(int f:vs[b].faces){
            auto& t=faces[f];
            offer(b,t.v[(t.index(b)+1)%3]);
        }
    }
    for(int f=0;f<nf;f++) if(faces[f].v[0]>=0)
        for(int j=0;j<3;j++){
            int i=faces[f].v[j];
            // Return source corner IDs, retaining each locked wedge separately.
            faces[f].v[j]=vs[i].locked?3*f+j:vs[i].corner;
        }
    return live;
}catch(...){return -2;}

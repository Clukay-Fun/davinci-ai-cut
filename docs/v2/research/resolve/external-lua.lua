print("shell",_VERSION,type(bmd),type(resolve))
if bmd and bmd.scriptapp then local r=bmd.scriptapp("Resolve") print("official scriptapp",r) if r then print(r:GetProductName(),r:GetVersionString()) end end

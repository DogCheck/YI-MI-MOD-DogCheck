param([string]$Bank, [string]$Cube, [string]$ExePath="$PSScriptRoot/../../../outputs/lut_m9_native/M1LUT转换工具.exe")
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Windows.Forms
$exe = Resolve-Path -LiteralPath $ExePath
$a=[Reflection.Assembly]::Load([IO.File]::ReadAllBytes($exe))
$t=$a.GetType('M1LutNative.MainForm')
$f=$t.GetConstructors()[0].Invoke(@([string[]]@(),$false))
$flags=[Reflection.BindingFlags]'Instance,NonPublic'
function field($n){$t.GetField($n,$flags).GetValue($f)}
function drop([string[]]$paths){
    $d=[Windows.Forms.DataObject]::new()
    $d.SetData('FileDrop',$paths)
    $e=[Windows.Forms.DragEventArgs]::new($d,0,0,0,1,1)
    $t.GetMethod('HandleDragDrop',$flags).Invoke($f,@($f,$e))
}
try {
    if(!(field '_append').Enabled){throw 'empty disabled'}
    drop @($Bank)
    (field '_list').Items[0].SubItems[2].Text
    if(!(field '_append').Enabled -or !(field '_bank')){throw 'bank failed'}
    drop @($Cube)
    if((field '_list').Items.Count -ne 2){throw 'cube failed'}
    $t.GetMethod('ClearAll',$flags).Invoke($f,@())
    drop @($Cube,$Bank)
    if((field '_list').Items.Count -ne 2 -or (field '_run').Enabled){throw 'mixed failed'}
    $t.GetMethod('ClearAll',$flags).Invoke($f,@())
    drop @($Cube)
    if(!(field '_run').Enabled -or !(field '_append').Enabled){throw 'cube only failed'}
    drop @($Bank)
    if((field '_list').Items.Count -ne 2){throw 'reverse order failed'}
    $t.GetMethod('ClearAll',$flags).Invoke($f,@())
    drop @((Split-Path -LiteralPath $Cube))
    if(!(field '_run').Enabled -or (field '_list').Items.Count -lt 1){throw 'folder failed'}
    'WinForms drop test passed'
} finally { $f.Dispose() }

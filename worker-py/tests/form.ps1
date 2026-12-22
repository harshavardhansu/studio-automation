# A small Windows Forms application for the desktop tests.
param([switch]$Stubborn)
Add-Type -AssemblyName System.Windows.Forms
$form = New-Object Windows.Forms.Form -Property @{ Text = 'Studio test: suppliers'; Width = 420; Height = 320; StartPosition = 'CenterScreen' }
$name = New-Object Windows.Forms.TextBox -Property @{ Name = 'txtName'; Top = 20; Left = 20; Width = 200 }
$country = New-Object Windows.Forms.ComboBox -Property @{ Name = 'cmbCountry'; Top = 60; Left = 20; DropDownStyle = 'DropDownList' }
[void]$country.Items.AddRange(@('India', 'Germany', 'France'))
$terms = New-Object Windows.Forms.CheckBox -Property @{ Name = 'chkTerms'; Text = 'I accept'; Top = 100; Left = 20 }
$save = New-Object Windows.Forms.Button -Property @{ Name = 'btnSave'; Text = 'Save'; Top = 140; Left = 20 }
$result = New-Object Windows.Forms.Label -Property @{ Name = 'lblResult'; Text = 'Nothing saved'; Top = 180; Left = 20; Width = 360 }
$save.Add_Click({
    if (-not $terms.Checked) { [void][Windows.Forms.MessageBox]::Show('Please accept the terms.', 'Studio test: warning'); return }
    $result.Text = "Saved $($name.Text) ($($country.Text)) as SUP-77"
})
if ($Stubborn) { $form.Add_FormClosing({ $_.Cancel = $true }) }
$form.Controls.AddRange(@($name, $country, $terms, $save, $result))
[void]$form.ShowDialog()

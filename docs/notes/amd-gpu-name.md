# AMD graphics get their real name

Spaced Monitor's GPU list named the Ryzen's built-in Radeon "AMD GPU
(0000:10:00.0)" because amdgpu exposes no sysfs product_name. AMD cards are
now named from their own `lspci -Dnn` description with GPU Manager's rule
(drop the class prefix, the [vvvv:dddd] ids and (rev ..); last [bracket] that
is not "AMD/ATI"/"AMD", prefixed "AMD" unless already there):
"Raphael [Radeon 610M]" reads as "AMD Radeon 610M". The lookup is cached per
device like [[amd-igpu-shared-memory]]'s built-in check, so a refresh never
runs lspci twice; when lspci is missing or silent, the old plain fallback
stays. Intel keeps its PCI-ids name reader (m02).
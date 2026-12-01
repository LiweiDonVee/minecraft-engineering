package mce.companionprobe.mixin;

import mce.companionprobe.ClientProbe;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(targets = "net.minecraft.class_310", remap = false)
public class ClientTick {
    @Inject(method = "method_1574", at = @At("TAIL"), remap = false)
    private void mce$inspect(CallbackInfo callback) {
        ClientProbe.tick(this);
    }
}

package com.example.porttest.mixin;

import java.io.File;
import net.minecraft.client.MinecraftClient;
import org.spongepowered.asm.mixin.Final;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Shadow;
import org.spongepowered.asm.mixin.Unique;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(MinecraftClient.class)
public class ClientMixin {
	@Shadow @Final public File runDirectory;
	@Unique private int porttest$ticks;

	@Inject(method = "tick", at = @At("HEAD"))
	private void porttest$onTick(CallbackInfo ci) {
		MinecraftClient self = (MinecraftClient) (Object) this;
		porttest$ticks++;
		if (porttest$ticks == 1) {
			System.out.println("[porttest] tick ok: running=" + self.running
				+ " cooldown=" + ((ClientAccessor) self).porttest$cooldown()
				+ " dir=" + (runDirectory != null));
		} else if (porttest$ticks == 100) {
			self.scheduleStop();
		}
	}
}

package com.example.porttest;

import net.fabricmc.api.ClientModInitializer;

public class PortTest implements ClientModInitializer {
	@Override
	public void onInitializeClient() {
		System.out.println("[porttest] initialized");
	}
}
